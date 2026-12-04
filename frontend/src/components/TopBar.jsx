import React from 'react';

export default function TopBar({ status, scanning, onStart, onStop, onScan, onTestTelegram }) {
  const isRunning = !!status?.running;
  return (
    <header className="topbar">
      <div className="brand">
        <div className="brand-mark">QE</div>
        <div>
          <h1>QUANTITATIVE SIGNAL ENGINE</h1>
          <p>Zuperior MT5 &amp; Binance Futures — Zero-Repaint Institutional Desk</p>
        </div>
      </div>

      <div className="controls">
        <span className={`status-pill ${isRunning ? 'running' : 'stopped'}`}>
          <span className="dot" />
          <span>{isRunning ? 'RUNNING' : 'STOPPED'}</span>
        </span>
        <span className="status-pill mono">{status?.execution_env || 'PAPER'}</span>
        <button className="btn btn-start" onClick={onStart} disabled={isRunning}>
          Start bot
        </button>
        <button className="btn btn-stop" onClick={onStop} disabled={!isRunning}>
          Stop bot
        </button>
        <button className="btn btn-accent" onClick={onScan} disabled={scanning}>
          {scanning ? 'Scanning...' : 'Scan markets'}
        </button>
        <button className="btn" onClick={onTestTelegram}>
          Test Telegram
        </button>
      </div>
    </header>
  );
}
