import React, { useState } from 'react';

export default function BacktestPanel({ onRunBacktest }) {
  const [symbol, setSymbol] = useState('BTCUSDT');
  const [days, setDays] = useState(14);
  const [running, setRunning] = useState(false);
  const [report, setReport] = useState(null);

  async function handleRun() {
    setRunning(true);
    try {
      const r = await onRunBacktest(symbol, days);
      if (r) setReport(r);
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="bt-body">
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '10px', alignItems: 'center' }}>
        <select value={symbol} onChange={(e) => setSymbol(e.target.value)}>
          <option value="BTCUSDT">Bitcoin (BTCUSDT / BTCUSD.pro)</option>
          <option value="ETHUSDT">Ethereum (ETHUSDT / ETHUSD.pro)</option>
          <option value="PAXGUSDT">Gold (PAXGUSDT / XAUUSD.pro)</option>
          <option value="USTEC">Nasdaq (USTEC / USTEC.pro)</option>
        </select>
        <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
          <option value={7}>7 days</option>
          <option value={14}>14 days</option>
          <option value={30}>30 days</option>
        </select>
        <button className="btn btn-accent" onClick={handleRun} disabled={running}>
          {running ? 'Running...' : 'Run backtest'}
        </button>
      </div>

      {!report ? (
        <div style={{ color: 'var(--muted)', fontSize: '13px' }}>
          Select an asset and run a walk-forward simulation using your configured account balance.
        </div>
      ) : (
        <div className="bt-grid">
          <div className="bt-stat">
            <div className="lbl">Total trades</div>
            <div className="val">
              {report.total_trades} ({report.winning_trades}W/{report.losing_trades}L)
            </div>
          </div>
          <div className="bt-stat">
            <div className="lbl">Win rate</div>
            <div className="val" style={{ color: 'var(--accent)' }}>
              {report.win_rate}%
            </div>
          </div>
          <div className="bt-stat">
            <div className="lbl">Profit factor</div>
            <div className="val" style={{ color: 'var(--green)' }}>
              {report.profit_factor}
            </div>
          </div>
          <div className="bt-stat">
            <div className="lbl">Net PnL</div>
            <div className="val" style={{ color: report.net_pnl >= 0 ? 'var(--green)' : 'var(--red)' }}>
              ${Number(report.net_pnl).toLocaleString()}
            </div>
          </div>
          <div className="bt-stat">
            <div className="lbl">Ending equity</div>
            <div className="val">${Number(report.ending_equity).toLocaleString()}</div>
          </div>
          <div className="bt-stat">
            <div className="lbl">Max drawdown</div>
            <div className="val" style={{ color: 'var(--red)' }}>
              {report.max_drawdown_pct}%
            </div>
          </div>
          <div className="bt-stat">
            <div className="lbl">Expectancy</div>
            <div className="val">
              {report.expectancy_r} R (${report.expectancy_usd})
            </div>
          </div>
          <div className="bt-stat">
            <div className="lbl">Sharpe ratio</div>
            <div className="val">{report.sharpe_ratio}</div>
          </div>
        </div>
      )}
    </div>
  );
}
