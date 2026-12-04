import React from 'react';

function badgeClass(regime) {
  if (regime === 'TRENDING_BULL') return 'badge-bull';
  if (regime === 'TRENDING_BEAR') return 'badge-bear';
  if (regime === 'MEAN_REVERTING') return 'badge-range';
  return 'badge-chop';
}

export default function MarketGrid({ markets }) {
  return (
    <section>
      <div className="section-head">
        <h2>Market surveillance &amp; regime classifier</h2>
        <span>Confirmed 5m closed-bar evaluation</span>
      </div>
      <div className="market-grid">
        {!markets?.length ? (
          <div className="market-card" style={{ color: 'var(--muted)' }}>
            Waiting for market feed.
          </div>
        ) : (
          markets.map((m) => (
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
              <div className="market-price mono">
                {m.price > 0
                  ? '$' + Number(m.price).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
                  : '--'}
              </div>
              <div className="market-meta mono">
                <span>ADX {Number(m.adx || 0).toFixed(1)}</span>
                <span>Spread {Number(m.spread_bps || 0).toFixed(1)} bps</span>
              </div>
              <div className="market-reason" title={m.reason || ''}>
                {m.reason || ''}
              </div>
            </div>
          ))
        )}
      </div>
    </section>
  );
}
