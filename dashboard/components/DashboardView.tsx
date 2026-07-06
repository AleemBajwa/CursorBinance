"use client";

import { Sparkline } from "./Sparkline";
import { VelocityGauge } from "./VelocityGauge";
import type { BotStatus } from "@/lib/types";

function fmt(n?: number | null, d = 2) {
  if (n == null || Number.isNaN(n)) return "—";
  return n.toLocaleString(undefined, {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  });
}

function fmtTime(ts?: number) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleTimeString();
}

function fmtDateTime(ts?: number) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function DashboardView({ data }: { data: BotStatus }) {
  const h = data.header;
  const rows = data.portfolio_rows || [];
  const net = data.net_portfolio;
  const bar = data.strategy_bar;
  const radar = data.candidate_radar || [];
  const closed = data.closed_trades || [];
  const closedSum = data.closed_trades_summary;
  const openCount = h?.active_portfolio_count ?? 0;

  return (
    <div className="dashboard">
      <header className="top-header">
        <div>
          <h1>
            ACTIVE PORTFOLIO ({openCount})
            {data.use_testnet && (
              <span className="testnet-tag">TESTNET</span>
            )}
          </h1>
          <div className="net-equity">
            {fmt(h?.net_equity_usdt, 6)} USDT NET EQUITY
          </div>
        </div>
        <div className="header-right">
          <div className="history-box">
            RETURNED HISTORY: {fmt(h?.returned_history_usdt, 2)} USDT (
            {(h?.returned_history_pct ?? 0) >= 0 ? "+" : ""}
            {fmt(h?.returned_history_pct, 2)}%)
          </div>
          <div className="link-status">
            LINK: {data.link_active !== false ? "ACTIVE" : "OFFLINE"}
            <span
              className={`link-dot ${data.link_active !== false ? "" : "off"}`}
            />
          </div>
        </div>
      </header>

      <div className="table-wrap">
        <table className="portfolio">
          <thead>
            <tr>
              <th>#</th>
              <th>TOKEN</th>
              <th>TREND (15M)</th>
              <th>ENTRY</th>
              <th>PRICE</th>
              <th>PEAK</th>
              <th>INVESTED (USDT)</th>
              <th>CURRENT (USDT)</th>
              <th>PEAK VAL</th>
              <th>PNL %</th>
              <th>VELOCITY</th>
              <th>RSI</th>
              <th>RS</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr
                key={`${row.index}-${row.token}`}
                className={row.is_cash ? "cash-row" : ""}
              >
                <td className="num">{row.index}</td>
                <td className="token-cell">
                  {row.token}
                  {row.is_cash && (
                    <>
                      <br />
                      <span className="cash-label">
                        UNINVESTED MARGIN / CASH BALANCE
                      </span>
                    </>
                  )}
                </td>
                <td>
                  {row.is_cash ? (
                    <span className="cash-label">—</span>
                  ) : (
                    <Sparkline data={row.trend_15m} />
                  )}
                </td>
                <td className="num">{fmt(row.entry, 4)}</td>
                <td className="num">{fmt(row.price, 4)}</td>
                <td className="num">{fmt(row.peak, 4)}</td>
                <td className="num">{fmt(row.invested, 2)}</td>
                <td className="num">{fmt(row.amount, 2)}</td>
                <td className="num">{fmt(row.peak_val, 2)}</td>
                <td
                  className={`num ${
                    row.pnl_pct >= 0 ? "pnl-pos" : "pnl-neg"
                  }`}
                >
                  {row.is_cash
                    ? "0.00%"
                    : `${row.pnl_pct >= 0 ? "" : ""}${fmt(row.pnl_pct, 2)}%`}
                </td>
                <td>
                  {row.is_cash ? (
                    "—"
                  ) : (
                    <VelocityGauge value={row.velocity} />
                  )}
                </td>
                <td className="num">
                  {row.rsi != null ? fmt(row.rsi, 1) : "—"}
                </td>
                <td className="num">
                  {row.rs != null ? fmt(row.rs, 2) : "—"}
                </td>
                <td>
                  {!row.is_cash && (
                    <span
                      className={`pill ${
                        row.sentiment === "BULLISH" ? "bullish" : "bearish"
                      }`}
                    >
                      {row.sentiment}
                    </span>
                  )}
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={14} style={{ color: "var(--muted)", padding: 24 }}>
                  No portfolio data — waiting for bot scan…
                </td>
              </tr>
            )}
          </tbody>
          {rows.length > 0 && (
            <tfoot>
              <tr className="net-portfolio-row">
                <td colSpan={6} className="net-portfolio-label">
                  NET PORTFOLIO
                </td>
                <td className="num net-portfolio-invested">
                  {fmt(
                    net?.invested_usdt ?? net?.gross,
                    2,
                  )}
                </td>
                <td className="num net-portfolio-current">
                  {fmt(
                    net?.current_usdt ?? net?.net_equity,
                    2,
                  )}
                </td>
                <td className="num net-portfolio-peak">
                  {fmt(
                    net?.peak_val_usdt ?? net?.peak_value,
                    2,
                  )}
                </td>
                <td
                  className={`num ${
                    (net?.pnl_pct ?? 0) >= 0 ? "pnl-pos" : "pnl-neg"
                  }`}
                >
                  {(net?.pnl_pct ?? 0) >= 0 ? "+" : ""}
                  {fmt(net?.pnl_pct, 2)}%
                </td>
                <td colSpan={4} className="net-portfolio-note">
                  {net?.positions_pnl_pct != null && (
                    <span className="cash-label">
                      Open positions:{" "}
                      {(net.positions_pnl_pct ?? 0) >= 0 ? "+" : ""}
                      {fmt(net.positions_pnl_pct, 2)}%
                    </span>
                  )}
                </td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>

      <h2 className="section-title closed-trades-title">
        CLOSED TRADES ({closedSum?.count ?? closed.length})
      </h2>
      <div className="table-wrap closed-trades-wrap">
        <table className="portfolio closed-trades">
          <thead>
            <tr>
              <th>#</th>
              <th>TOKEN</th>
              <th>CLOSED</th>
              <th>INVESTED (USDT)</th>
              <th>RETURNED (USDT)</th>
              <th>PNL (USDT)</th>
              <th>PNL %</th>
              <th>HOLD</th>
              <th>EXIT REASON</th>
            </tr>
          </thead>
          <tbody>
            {closed.map((t, i) => (
              <tr key={t.id ?? `${t.symbol}-${t.closed_at}`}>
                <td className="num">{i + 1}</td>
                <td className="token-cell">{t.token}</td>
                <td className="closed-at">{fmtDateTime(t.closed_at)}</td>
                <td className="num">{fmt(t.invested_usdt, 2)}</td>
                <td className="num">{fmt(t.returned_usdt, 2)}</td>
                <td
                  className={`num ${
                    t.pnl_usdt >= 0 ? "pnl-pos" : "pnl-neg"
                  }`}
                >
                  {t.pnl_usdt >= 0 ? "+" : ""}
                  {fmt(t.pnl_usdt, 2)}
                </td>
                <td
                  className={`num ${
                    t.pnl_pct >= 0 ? "pnl-pos" : "pnl-neg"
                  }`}
                >
                  {t.pnl_pct >= 0 ? "+" : ""}
                  {fmt(t.pnl_pct, 2)}%
                </td>
                <td className="num">
                  {t.hold_minutes != null
                    ? `${fmt(t.hold_minutes, 0)}m`
                    : "—"}
                </td>
                <td>
                  <span className="exit-reason" title={t.exit_reason}>
                    {t.exit_label}
                  </span>
                </td>
              </tr>
            ))}
            {closed.length === 0 && (
              <tr>
                <td colSpan={9} className="empty-closed">
                  No closed trades recorded yet. Exits are logged from the
                  next close onward.
                </td>
              </tr>
            )}
          </tbody>
          {closed.length > 0 && closedSum && (
            <tfoot>
              <tr className="net-portfolio-row closed-summary-row">
                <td colSpan={3} className="net-portfolio-label">
                  ALL CLOSED
                </td>
                <td className="num">
                  {fmt(closedSum.invested_usdt, 2)}
                </td>
                <td className="num">
                  {fmt(closedSum.returned_usdt, 2)}
                </td>
                <td
                  className={`num ${
                    closedSum.pnl_usdt >= 0 ? "pnl-pos" : "pnl-neg"
                  }`}
                >
                  {closedSum.pnl_usdt >= 0 ? "+" : ""}
                  {fmt(closedSum.pnl_usdt, 2)}
                </td>
                <td
                  className={`num ${
                    closedSum.pnl_pct >= 0 ? "pnl-pos" : "pnl-neg"
                  }`}
                >
                  {closedSum.pnl_pct >= 0 ? "+" : ""}
                  {fmt(closedSum.pnl_pct, 2)}%
                </td>
                <td colSpan={2} className="net-portfolio-note">
                  <span className="cash-label">
                    W {closedSum.wins} / L {closedSum.losses}
                  </span>
                </td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>

      <div className="strategy-bar">
        <div className="strategy-item">
          <label>MARKET REGIME</label>
          <div
            className={`val ${
              bar?.market_regime === "BULL" ? "regime-bull" : "regime-bear"
            }`}
          >
            ● {bar?.market_regime ?? "—"}
          </div>
        </div>
        <div className="strategy-item">
          <label>LIQUIDITY SCALING</label>
          <div className="val">
            <span className="liq-val">${fmt(bar?.liquidity_usdt, 2)} USDT</span>
            {" = "}
            <span className="liq-slots">
              {bar?.open_slots ?? 0}/{bar?.max_slots ?? 0} COINS
            </span>
          </div>
        </div>
        <div className="strategy-item">
          <label>POSITION SIZING</label>
          <div className="val">${fmt(bar?.per_trade_usdt, 2)} PER TRADE</div>
        </div>
        <div className="strategy-item heartbeat-wrap">
          <label>STRATEGIST HEARTBEAT</label>
          <div className="heartbeat-time">
            {fmtTime(bar?.heartbeat_time)}
          </div>
          <div className="scan-pill">
            SCANNING {bar?.scanning_assets ?? 0} ASSETS
          </div>
        </div>
      </div>

      <h2 className="radar-title">CANDIDATE RADAR (THE HUNT - TOP 5)</h2>
      <div className="radar-grid">
        {radar.map((c) => {
          const overbought =
            c.status_label.includes("RSI") ||
            (c.rsi != null && c.rsi > 70);
          return (
            <div className="radar-card" key={c.symbol}>
              <div className="token-name">{c.token}</div>
              <div className="radar-row">
                <span className="k">VELOCITY</span>
                <span className="v green">{fmt(c.velocity, 1)}</span>
              </div>
              <div className="radar-row">
                <span className="k">RSI</span>
                <span className={`v ${overbought ? "red" : ""}`}>
                  {c.rsi != null ? fmt(c.rsi, 1) : "—"}
                </span>
              </div>
              <div className="radar-row">
                <span className="k">4H PUMP</span>
                <span
                  className={`v ${
                    (c.pump_4h_pct ?? 0) < 0 ? "red" : "green"
                  }`}
                >
                  {c.pump_4h_pct != null
                    ? `${c.pump_4h_pct >= 0 ? "+" : ""}${fmt(c.pump_4h_pct, 1)}%`
                    : "—"}
                </span>
              </div>
              <div className="radar-row">
                <span className="k">RS</span>
                <span className="v yellow">{fmt(c.rs, 2)}</span>
              </div>
              <div className="radar-status">{c.status_label}</div>
            </div>
          );
        })}
        {radar.length === 0 &&
          [1, 2, 3, 4, 5].map((i) => (
            <div className="radar-card" key={i}>
              <div className="token-name">—</div>
              <div className="radar-status">SCANNING…</div>
            </div>
          ))}
      </div>
    </div>
  );
}
