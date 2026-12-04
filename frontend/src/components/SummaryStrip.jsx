import React from 'react';

export default function SummaryStrip({ status, config, signalCount }) {
  const equity = Number(status?.account_equity ?? 10000);
  const riskPct = Number(status?.risk_percent ?? 1.0);
  const riskDollar = Number(status?.risk_dollar ?? 100);
  const activeCount = status?.active_symbols?.length ?? 4;
  const telegramOn = !!status?.enable_telegram;

  return (
    <section className="summary-strip">
      <div className="summary-cell">
        <div className="summary-label">Account balance</div>
        <div className="summary-value mono">
          ${equity.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
        </div>
        <div className="summary-sub">Dynamic sizing base</div>
      </div>
      <div className="summary-cell">
        <div className="summary-label">Risk per trade</div>
        <div className="summary-value mono">
          {riskPct}% (${riskDollar.toFixed(2)})
        </div>
        <div className="summary-sub">Min R:R 1:{config?.min_rr_ratio ?? 2.5}</div>
      </div>
      <div className="summary-cell">
        <div className="summary-label">Signals logged</div>
        <div className="summary-value mono">{signalCount}</div>
        <div className="summary-sub">SQLite trades.db</div>
      </div>
      <div className="summary-cell">
        <div className="summary-label">Active pairs</div>
        <div className="summary-value mono">{activeCount} / 4</div>
        <div className="summary-sub">BTC, ETH, Gold, Nasdaq</div>
      </div>
      <div className="summary-cell">
        <div className="summary-label">Telegram alerts</div>
        <div className="summary-value mono" style={{ color: telegramOn ? 'var(--green)' : 'var(--muted)' }}>
          {telegramOn ? 'ENABLED' : 'DISABLED'}
        </div>
        <div className="summary-sub">Uptime: {status?.uptime_seconds ?? 0}s</div>
      </div>
    </section>
  );
}
