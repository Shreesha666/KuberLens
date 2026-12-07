"""
Intelligent Stock Search Engine.
Provides multi-token matching, typo tolerance / fuzzy similarity scoring,
and on-demand dynamic lookup for newly listed / unseeded equities.
"""
import difflib
import hashlib
import logging
import re

from django.db.models import Q

from apps.instruments.models import Exchange, ExchangeListing, Instrument

logger = logging.getLogger(__name__)

_NOISE_TOKENS = {"&", "and", "ltd", "ltd.", "limited", "pvt", "private", "inc", "co"}
_EXCHANGE_TOKENS = {"nse", "bse"}


def _extract_search_tokens(query: str, strip_exchange: bool = False) -> list[str]:
    raw_tokens = re.findall(r"[A-Za-z0-9]+", query.lower())
    filtered = [
        t for t in raw_tokens
        if t not in _NOISE_TOKENS and (not strip_exchange or t not in _EXCHANGE_TOKENS)
    ]
    return filtered or raw_tokens


def _extract_exchange_hint(query: str) -> str | None:
    tokens = re.findall(r"[A-Za-z0-9]+", query.lower())
    has_bse = "bse" in tokens
    has_nse = "nse" in tokens
    if has_bse and not has_nse:
        return "BSE"
    if has_nse and not has_bse:
        return "NSE"
    return None


def smart_stock_search(query: str, limit: int = 8, allow_external_lookup: bool = True) -> list[ExchangeListing]:
    """
    Intelligent stock search with:
    1. Direct exact symbol, prefix, and tokenized keyword matching.
    2. Typo-tolerant fuzzy matching (e.g. 'badhan bank' -> 'Bandhan Bank', 'relaince' -> 'Reliance').
    3. On-demand dynamic resolution for unseeded / newly listed NSE & BSE stocks (e.g. 'URBANCO', 'BHATIA').
    """
    q = query.strip()
    if not q:
        return []

    q_lower = q.lower()
    q_words = _extract_search_tokens(q)

    # 1. Exact & Prefix Matches (Highest Priority)
    exact_matches = list(
        ExchangeListing.objects.filter(is_tradeable=True)
        .filter(Q(symbol__iexact=q) | Q(instrument__display_name__iexact=q))
        .select_related("instrument", "exchange")[:limit]
    )
    seen_ids = {item.id for item in exact_matches}

    # Prefix matches (e.g. 'ioc', 'rel', 'tata')
    prefix_matches = list(
        ExchangeListing.objects.filter(is_tradeable=True)
        .filter(Q(symbol__istartswith=q) | Q(instrument__display_name__istartswith=q))
        .exclude(id__in=seen_ids)
        .select_related("instrument", "exchange")[:limit]
    )
    for item in prefix_matches:
        seen_ids.add(item.id)

    # Multi-token conjunction (every query word appears somewhere in symbol, exchange, display name, legal name, or isin)
    token_q = Q(is_tradeable=True)
    for word in q_words:
        token_q &= (
            Q(symbol__icontains=word)
            | Q(exchange__code__iexact=word)
            | Q(instrument__display_name__icontains=word)
            | Q(instrument__legal_name__icontains=word)
            | Q(instrument__isin__icontains=word)
        )
    token_matches = list(
        ExchangeListing.objects.filter(token_q)
        .exclude(id__in=seen_ids)
        .select_related("instrument", "exchange")[:limit]
    )
    for item in token_matches:
        seen_ids.add(item.id)

    direct_matches = exact_matches + prefix_matches + token_matches
    results = list(direct_matches)

    # 2. Typo-Tolerant Fuzzy Matching
    # If we have fewer than limit results, check for fuzzy/typo matches
    if len(results) < limit:
        all_tradeable = list(
            ExchangeListing.objects.filter(is_tradeable=True)
            .exclude(id__in=seen_ids)
            .select_related("instrument", "exchange")
        )
        scored_candidates = []
        for listing in all_tradeable:
            sym = listing.symbol.lower()
            disp = listing.instrument.display_name.lower()
            legal = listing.instrument.legal_name.lower()
            clean_legal = re.sub(r"\s+(limited|ltd\.?)$", "", legal, flags=re.IGNORECASE).strip()
            words_in_name = clean_legal.split() + disp.split() + [sym]

            # Whole string similarity
            whole_sym = difflib.SequenceMatcher(None, q_lower, sym).ratio()
            whole_disp = difflib.SequenceMatcher(None, q_lower, disp).ratio()
            whole_clean = difflib.SequenceMatcher(None, q_lower, clean_legal).ratio()

            # Word-by-word matching
            matched_words = 0
            total_word_ratio = 0.0
            matched_first = False
            for idx, qw in enumerate(q_words):
                best_w = 0.0
                for w in words_in_name:
                    r = difflib.SequenceMatcher(None, qw, w).ratio()
                    if r > best_w:
                        best_w = r
                if qw in sym or qw in disp or qw in clean_legal:
                    matched_words += 1
                    total_word_ratio += 1.0
                    if idx == 0:
                        matched_first = True
                elif best_w >= 0.72:
                    matched_words += 1
                    total_word_ratio += best_w
                    if idx == 0:
                        matched_first = True

            coverage = matched_words / len(q_words) if q_words else 0
            avg_sim = total_word_ratio / len(q_words) if q_words else 0
            is_nse_bonus = 0.25 if listing.exchange.code == "NSE" and not listing.symbol.isdigit() else 0.0

            score = (coverage * 3.0) + avg_sim + max(whole_sym, whole_disp, whole_clean) + is_nse_bonus
            if coverage >= 0.65 and avg_sim >= 0.65 and (len(q_words) <= 2 or matched_first):
                scored_candidates.append((score, listing))

        scored_candidates.sort(key=lambda x: x[0], reverse=True)
        for _, candidate in scored_candidates:
            if candidate.id not in seen_ids:
                seen_ids.add(candidate.id)
                results.append(candidate)
                if len(results) >= limit:
                    break

    # 3. Ensure sibling exchange listing (BSE <-> NSE) when results resolve to a single instrument
    #    (covers exact symbol matches, single-company prefix/name matches, and exchange-hint queries)
    exchange_hint = _extract_exchange_hint(q)
    if not results and exchange_hint and allow_external_lookup:
        base_tokens = _extract_search_tokens(q, strip_exchange=True)
        base_q = " ".join(base_tokens)
        if base_q and base_q.lower() != q_lower:
            base_hits = smart_stock_search(base_q, limit=limit, allow_external_lookup=False)
            for hit in base_hits[:3]:
                if hit.exchange.code == exchange_hint:
                    if hit.id not in seen_ids:
                        seen_ids.add(hit.id)
                        results.append(hit)
                else:
                    sib = ensure_sibling_exchange_listing(hit)
                    if sib and sib.exchange.code == exchange_hint and sib.id not in seen_ids:
                        seen_ids.add(sib.id)
                        results.append(sib)

    if results and allow_external_lookup and not exchange_hint:
        candidate_group = exact_matches or direct_matches or results
        unique_inst_ids = {item.instrument_id for item in candidate_group}
        if len(unique_inst_ids) == 1:
            primary_hit = candidate_group[0]
            sibling = ensure_sibling_exchange_listing(primary_hit)
            if sibling and sibling.id not in seen_ids:
                seen_ids.add(sibling.id)
                results.insert(1, sibling)

    # 4. On-Demand Dynamic Resolution (Fallback for unseeded / newly listed NSE & BSE stocks)
    if not results and allow_external_lookup and len(q) >= 3:
        registered_listings = resolve_and_register_stocks(q)
        for ext_listing in registered_listings:
            if ext_listing.id not in seen_ids:
                seen_ids.add(ext_listing.id)
                results.append(ext_listing)

    return results[:limit]


def _classify_market_cap(market_cap_raw) -> str:
    if not market_cap_raw:
        return "MID"
    try:
        mcap_cr = float(market_cap_raw) / 10000000.0
    except (TypeError, ValueError):
        return "MID"
    if mcap_cr >= 20000:
        return "LARGE"
    if mcap_cr >= 5000:
        return "MID"
    if mcap_cr >= 500:
        return "SMALL"
    return "MICRO"


def _build_yahoo_search_queries(query: str) -> list[str]:
    """Builds progressive query fallbacks so full legal names like '... & Retail India Ltd' still match."""
    variants: list[str] = []
    tokens = _extract_search_tokens(query, strip_exchange=True)
    raw_stripped = query.strip()
    if _extract_exchange_hint(raw_stripped) is None:
        variants.append(raw_stripped)
    if tokens:
        cleaned = " ".join(tokens)
        if cleaned.lower() not in {v.lower() for v in variants}:
            variants.append(cleaned)
        no_india = [t for t in tokens if t != "india"]
        if no_india and " ".join(no_india).lower() not in {v.lower() for v in variants}:
            variants.append(" ".join(no_india))
        if len(no_india) > 2:
            short_q = " ".join(no_india[:2])
            if short_q.lower() not in {v.lower() for v in variants}:
                variants.append(short_q)
    return variants or [raw_stripped]


def _register_venue_listing(
    sym: str,
    exchange_code: str,
    shared_instrument: Instrument | None = None,
) -> ExchangeListing | None:
    """Fetches Yahoo metadata for `<sym>.NS` or `<sym>.BO` and registers its ExchangeListing."""
    import yfinance as yf

    yahoo_suffix = ".NS" if exchange_code == "NSE" else ".BO"
    try:
        ticker = yf.Ticker(f"{sym}{yahoo_suffix}")
        fast_info = getattr(ticker, "fast_info", None)
        last_p = None
        try:
            last_p = getattr(fast_info, "last_price", None)
        except Exception:
            last_p = None

        full_info = {}
        try:
            full_info = ticker.info or {}
        except Exception:
            pass

        if last_p is None:
            last_p = full_info.get("currentPrice") or full_info.get("regularMarketPrice") or full_info.get("previousClose")
        if last_p is None:
            return None

        target_exchange, _ = Exchange.objects.get_or_create(
            code=exchange_code,
            defaults={
                "name": "National Stock Exchange of India" if exchange_code == "NSE" else "Bombay Stock Exchange",
                "country": "India",
                "currency": "INR",
            },
        )

        inst = shared_instrument
        if inst is None:
            existing_sibling = (
                ExchangeListing.objects.filter(symbol=sym)
                .select_related("instrument")
                .first()
            )
            if existing_sibling:
                inst = existing_sibling.instrument

        legal_name = full_info.get("longName") or full_info.get("shortName") or sym
        display_name = re.sub(r"\s*(\(India\))?\s*(Limited|Ltd\.?)$", "", legal_name, flags=re.IGNORECASE).strip() or sym
        if inst is None:
            sector = full_info.get("sector") or "General"
            industry = full_info.get("industry") or "General"
            raw_isin = full_info.get("isin")
            isin = raw_isin if raw_isin and raw_isin != "-" else f"IN{hashlib.sha1(sym.encode()).hexdigest()[:10].upper()}"
            cap_category = _classify_market_cap(full_info.get("marketCap"))

            inst, _ = Instrument.objects.get_or_create(
                isin=isin,
                defaults={
                    "display_name": display_name[:150],
                    "legal_name": legal_name[:255],
                    "sector": sector[:100],
                    "industry": industry[:100],
                    "market_cap_category": cap_category,
                    "is_active": True,
                },
            )

        has_primary = ExchangeListing.objects.filter(instrument=inst, is_primary=True).exists()
        listing, _ = ExchangeListing.objects.get_or_create(
            symbol=sym,
            exchange=target_exchange,
            defaults={
                "instrument": inst,
                "trading_symbol": f"{sym}-EQ" if exchange_code == "NSE" else sym,
                "series_or_group": "EQ" if exchange_code == "NSE" else "B",
                "is_primary": not has_primary,
                "is_tradeable": True,
            },
        )

        # Save initial MarketQuote + backfill historical candles & indicators
        try:
            from datetime import timedelta
            from decimal import Decimal

            from django.utils import timezone

            from apps.market.models import MarketQuote
            from services.indicators.calculator import TechnicalIndicatorCalculator
            from services.market_data.service import MarketDataService

            now = timezone.now()
            p_dec = Decimal(str(round(float(last_p), 2)))
            prev_close = full_info.get("previousClose") or getattr(fast_info, "previous_close", None) or last_p
            prev_dec = Decimal(str(round(float(prev_close), 2)))
            chg = p_dec - prev_dec
            chg_pct = round((chg / prev_dec * Decimal("100.0")), 2) if prev_dec else Decimal("0.00")

            MarketQuote.objects.update_or_create(
                listing=listing,
                defaults={
                    "source_provider": "YAHOO",
                    "source_type": "DELAYED",
                    "freshness_status": "FRESH",
                    "source_timestamp": now,
                    "retrieved_at": now,
                    "price": p_dec,
                    "open": Decimal(str(round(float(full_info.get("open") or last_p), 2))),
                    "high": Decimal(str(round(float(full_info.get("dayHigh") or last_p), 2))),
                    "low": Decimal(str(round(float(full_info.get("dayLow") or last_p), 2))),
                    "close": p_dec,
                    "previous_close": prev_dec,
                    "change": chg,
                    "change_percent": chg_pct,
                    "volume": full_info.get("volume") or 0,
                },
            )

            end_d = now.date()
            start_d = end_d - timedelta(days=365)
            candles = MarketDataService.get_historical_candles(
                listing, start_date=start_d, end_date=end_d, interval="1d", fetch_if_missing=True
            )
            if candles:
                TechnicalIndicatorCalculator.compute_and_store_snapshots(listing, candles)
        except Exception as e:
            logger.debug("Initial quote/candle backfill error for '%s' (%s): %s", sym, exchange_code, e)

        logger.info("Dynamically registered %s stock '%s' (%s) to universe", exchange_code, sym, display_name)
        return listing
    except Exception as e:
        logger.debug("Failed registering '%s' (%s): %s", sym, exchange_code, e)
        return None


def ensure_sibling_exchange_listing(listing: ExchangeListing) -> ExchangeListing | None:
    """
    If an instrument currently has only NSE (or only BSE) in the local DB,
    checks Yahoo Finance once for the sibling exchange listing (e.g. MARSONS.BO)
    and attaches it to the same Instrument.
    """
    from django.core.cache import cache

    sibling_exch = "BSE" if listing.exchange.code == "NSE" else "NSE"
    existing_sibling = (
        ExchangeListing.objects.filter(instrument=listing.instrument, exchange__code=sibling_exch, is_tradeable=True)
        .select_related("instrument", "exchange")
        .first()
    )
    if existing_sibling:
        return existing_sibling

    cache_key = f"sibling_exchange_checked:{listing.instrument_id}:{sibling_exch}"
    if cache.get(cache_key):
        return None

    sibling = _register_venue_listing(listing.symbol, sibling_exch, shared_instrument=listing.instrument)
    cache.set(cache_key, True, 86400)
    return sibling


def resolve_and_register_stocks(query: str) -> list[ExchangeListing]:
    """
    Dynamically looks up unseeded Indian equities (both NSE .NS and BSE .BO) via yfinance
    and registers all available venues under the same Instrument.
    """
    import yfinance as yf

    exchange_hint = _extract_exchange_hint(query)
    non_exch_tokens = _extract_search_tokens(query, strip_exchange=True)
    clean_sym = re.sub(r"[^A-Za-z0-9]", "", "".join(non_exch_tokens) if exchange_hint else query).upper()
    candidates: list[tuple[str, str]] = []
    seen_candidates: set[tuple[str, str]] = set()

    def _add_candidate(sym_code: str, exch_code: str):
        pair = (sym_code.upper(), exch_code.upper())
        if pair not in seen_candidates:
            seen_candidates.add(pair)
            candidates.append(pair)

    for search_q in _build_yahoo_search_queries(query):
        try:
            s = yf.Search(search_q, max_results=6)
            found_any = False
            for q_item in getattr(s, "quotes", []):
                raw_sym = (q_item.get("symbol") or "").upper()
                if raw_sym.endswith(".NS"):
                    _add_candidate(raw_sym[:-3], "NSE")
                    found_any = True
                elif raw_sym.endswith(".BO"):
                    _add_candidate(raw_sym[:-3], "BSE")
                    found_any = True
            if found_any:
                break
        except Exception as e:
            logger.debug("External symbol search error for '%s': %s", search_q, e)

    if clean_sym and len(clean_sym) <= 20:
        if exchange_hint == "BSE":
            _add_candidate(clean_sym, "BSE")
            _add_candidate(clean_sym, "NSE")
        else:
            _add_candidate(clean_sym, "NSE")
            _add_candidate(clean_sym, "BSE")

    registered: list[ExchangeListing] = []
    # Group by base symbol so we register NSE + BSE for the matched equity together
    for sym, exchange_code in candidates:
        listing = _register_venue_listing(sym, exchange_code)
        if listing:
            registered.append(listing)
            sibling_exch = "BSE" if exchange_code == "NSE" else "NSE"
            sib = _register_venue_listing(sym, sibling_exch, shared_instrument=listing.instrument)
            if sib:
                registered.append(sib)
            break

    return registered


def resolve_and_register_stock(query: str) -> ExchangeListing | None:
    """Backward-compatible wrapper returning the primary resolved ExchangeListing."""
    listings = resolve_and_register_stocks(query)
    return listings[0] if listings else None

