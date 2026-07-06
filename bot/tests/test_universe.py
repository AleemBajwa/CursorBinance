import universe


def _ticker(symbol, vol=1000.0, count=100):
    return {"symbol": symbol, "quoteVolume": str(vol), "count": count}


def test_filter_excludes_non_usdt():
    tickers = [_ticker("BTCUSDT"), _ticker("ETHBTC"), _ticker("BNBETH")]
    out = universe.filter_usdt_pairs(tickers)
    assert [t["symbol"] for t in out] == ["BTCUSDT"]


def test_filter_blacklist_bases():
    tickers = [
        _ticker("BTCUSDT"), _ticker("USDCUSDT"),
        _ticker("FDUSDUSDT"), _ticker("USD1USDT"),
        _ticker("RLUSDUSDT"), _ticker("ETHUSDT"),
    ]
    out = universe.filter_usdt_pairs(tickers)
    syms = {t["symbol"] for t in out}
    assert "BTCUSDT" in syms
    assert "ETHUSDT" in syms
    assert "USDCUSDT" not in syms
    assert "FDUSDUSDT" not in syms
    assert "USD1USDT" not in syms
    assert "RLUSDUSDT" not in syms


def test_filter_excludes_leveraged_tokens():
    tickers = [_ticker("BTCUPUSDT"), _ticker("ETHBULLUSDT"), _ticker("BTCDOWNUSDT")]
    assert universe.filter_usdt_pairs(tickers) == []


def test_rank_top_n_sorts_by_volume():
    tickers = [
        _ticker("AAAUSDT", vol=10),
        _ticker("BBBUSDT", vol=100),
        _ticker("CCCUSDT", vol=50),
    ]
    top = universe.rank_top_n(tickers, n=2)
    assert top == ["BBBUSDT", "CCCUSDT"]


class _FakeFetcher:
    def __init__(self, tickers):
        self.tickers = tickers
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.tickers


def test_universe_manager_refresh_cache(tmp_path, monkeypatch):
    tickers = [_ticker("BTCUSDT", vol=999), _ticker("ETHUSDT", vol=500)]
    fetch = _FakeFetcher(tickers)
    mgr = universe.UniverseManager(get_tickers=fetch, refresh_seconds=10_000)
    syms = mgr.refresh()
    assert syms == ["BTCUSDT", "ETHUSDT"]
    # Second call within window should not re-fetch
    mgr.refresh()
    assert fetch.calls == 1
    # Force refresh always re-fetches
    mgr.refresh(force=True)
    assert fetch.calls == 2


def test_universe_manager_handles_empty_response():
    fetch = _FakeFetcher([])
    mgr = universe.UniverseManager(get_tickers=fetch, refresh_seconds=10_000)
    syms = mgr.refresh()
    assert syms == []  # keeps empty cache, does not crash
