import React from 'react';

function badgeClass(regime) {
  if (regime === 'TRENDING_BULL') return 'badge-bull';
  if (regime === 'TRENDING_BEAR') return 'badge-bear';
  if (regime === 'MEAN_REVERTING') return 'badge-range';
  return 'badge-chop';
}

function rsiColor(rsi) {
  if (rsi >= 70) return 'var(--red)';
  if (rsi <= 30) return 'var(--green)';
  if (rsi >= 45 && rsi <= 68) return 'var(--accent)';
  return 'var(--text)';
}

export default function MarketGrid({ markets }) {
  return (
    <section>
      <div className="section-head">
        <h2>Market surveillance &amp; pre-trade context</h2>
        <span>Confirmed 5m closed-bar evaluation (RSI sweet-spot: 45-68 Long / 32-55 Short)</span>
      </div>
      <div className="market-grid">
        {!markets?.length ? (
          <div className="market-card" style={{ color: 'var(--muted)' }}>
            Waiting for market feed.
          </div>
        ) : (
          markets.map((m) => {
            const rsi = Number(m.rsi ?? 50);
            const emaDist = Number(m.ema21_dist_pct ?? 0);
            const bullMacro = Number(m.ema50 || 0) >= Number(m.ema200 || 0);
            return (
              <div className="market-card" key={m.symbol}>
                <div className="market-head">
                  <div>
                    <div className="market-name">{m.asset_name}</div>
                    <div className="market-mt5">
                      {m.primary_mt5} ({m.symbol})
                    </div>
                  </div>
                  <span className={`badge ${badgeClass(m.regime)}`}>{m.regime}</span>
                </div>

                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
                  <div className="market-price mono">
                    {m.price > 0
                      ? '$' + Number(m.price).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
                      : '--'}
                  </div>
                  <span className="mono" style={{ fontSize: '11px', color: emaDist >= 0 ? 'var(--green)' : 'var(--red)' }}>
                    {emaDist >= 0 ? '+' : ''}
                    {emaDist.toFixed(2)}% vs EMA21
                  </span>
                </div>

                <div className="rsi-row">
                  <span className="mono" style={{ fontSize: '11px', color: 'var(--muted)' }}>
                    RSI(14): <strong style={{ color: rsiColor(rsi) }}>{rsi.toFixed(1)}</strong>
                  </span>
                  <div className="rsi-track">
                    <div className="rsi-fill" style={{ width: `${Math.min(100, Math.max(0, rsi))}%`, background: rsiColor(rsi) }} />
                  </div>
                </div>

                <div className="market-meta mono">
                  <span>ADX {Number(m.adx || 0).toFixed(1)}</span>
                  <span>{m.ema50 ? (bullMacro ? 'EMA50>200' : 'EMA50<200') : 'EMA --'}</span>
                  <span>{Number(m.spread_bps || 0).toFixed(1)} bps</span>
                </div>
                <div className="market-reason" title={m.reason || ''}>
                  {m.reason || ''}
                </div>
              </div>
            );
          })
        )}
      </div>
    </section>
  );
}
