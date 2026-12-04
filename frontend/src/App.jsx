import React, { useCallback, useEffect, useRef, useState } from 'react';
import TopBar from './components/TopBar.jsx';
import SessionStrip from './components/SessionStrip.jsx';
import SummaryStrip from './components/SummaryStrip.jsx';
import MarketGrid from './components/MarketGrid.jsx';
import SignalsTable from './components/SignalsTable.jsx';
import BacktestPanel from './components/BacktestPanel.jsx';
import ConfigStudio from './components/ConfigStudio.jsx';
import TelemetryConsole from './components/TelemetryConsole.jsx';

async function apiFetch(url, method = 'GET', body = null) {
  const opts = { method, headers: { 'Content-Type': 'application/json' } };
  if (body !== null) opts.body = JSON.stringify(body);
  const res = await fetch(url, opts);
  return await res.json();
}

export default function App() {
  const [status, setStatus] = useState(null);
  const [config, setConfig] = useState(null);
  const [markets, setMarkets] = useState([]);
  const [signals, setSignals] = useState([]);
  const [logs, setLogs] = useState([]);
  const [activeTab, setActiveTab] = useState('signals');
  const [symFilter, setSymFilter] = useState('ALL');
  const [dirFilter, setDirFilter] = useState('ALL');
  const [scanning, setScanning] = useState(false);
  const [toast, setToast] = useState(null);
  const toastTimer = useRef(null);

  const showToast = useCallback((message, isError = false) => {
    setToast({ message, isError });
    clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 3500);
  }, []);

  useEffect(() => {
    let ws;
    let reconnectTimer;
    let alive = true;

    function connect() {
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      ws = new WebSocket(`${proto}//${window.location.host}/ws`);
      ws.onmessage = (ev) => {
        if (!alive) return;
        const msg = JSON.parse(ev.data);
        if (msg.type === 'init') {
          setStatus(msg.status);
          setConfig(msg.config);
          setMarkets(msg.markets || []);
          setSignals(msg.signals || []);
          setLogs(msg.logs || []);
        } else if (msg.type === 'status') {
          setStatus(msg.data);
        } else if (msg.type === 'config') {
          setConfig(msg.data);
        } else if (msg.type === 'market') {
          setMarkets((prev) => {
            const idx = prev.findIndex((m) => m.symbol === msg.data.symbol);
            if (idx === -1) return [...prev, msg.data];
            const next = [...prev];
            next[idx] = msg.data;
            return next;
          });
        } else if (msg.type === 'signal') {
          setSignals((prev) => [msg.data, ...prev]);
          showToast(`New signal: ${msg.data.direction} ${msg.data.asset_name} @ $${msg.data.entry_price}`);
        } else if (msg.type === 'log') {
          setLogs((prev) => [...prev.slice(-199), msg.data]);
        }
      };
      ws.onclose = () => {
        if (alive) reconnectTimer = setTimeout(connect, 3000);
      };
    }

    connect();
    return () => {
      alive = false;
      clearTimeout(reconnectTimer);
      if (ws) ws.close();
    };
  }, [showToast]);

  async function handleStart() {
    const res = await apiFetch('/api/bot/start', 'POST');
    setStatus(res);
    showToast(`Bot started in ${res.execution_env} mode`);
  }

  async function handleStop() {
    const res = await apiFetch('/api/bot/stop', 'POST');
    setStatus(res);
    showToast('Bot stopped');
  }

  async function handleScan() {
    setScanning(true);
    try {
      const res = await apiFetch('/api/scan', 'POST');
      if (res.markets) setMarkets(res.markets);
      const sigRes = await apiFetch('/api/signals?limit=100');
      setSignals(sigRes.signals || []);
      showToast('Closed-bar market scan complete');
    } finally {
      setScanning(false);
    }
  }

  async function handleSaveConfig(payload) {
    const res = await apiFetch('/api/config', 'POST', payload);
    if (res.ok) {
      setConfig(res.config);
      setStatus(res.status);
      showToast('Configuration saved and applied');
    } else {
      showToast(res.error || 'Failed to save configuration', true);
    }
  }

  async function handleTestTelegram() {
    const res = await apiFetch('/api/telegram/test', 'POST');
    showToast(res.message || (res.ok ? 'Telegram test sent' : 'Telegram test failed'), !res.ok);
  }

  async function handleSendSample() {
    const res = await apiFetch('/api/telegram/sample', 'POST');
    showToast(res.message || 'Sample signal dispatched', !res.ok);
  }

  async function handleOpenZuperior() {
    const res = await apiFetch('/api/zuperior/open', 'POST');
    showToast(
      res.ok
        ? res.logged_in
          ? 'Zuperior terminal is open and logged in'
          : 'Zuperior browser opened — please log in interactively'
        : res.error || 'Start zuperior-bridge/bridge.js first',
      !res.ok
    );
  }

  async function handleCheckZuperior() {
    const res = await apiFetch('/api/zuperior/health');
    showToast(
      res.ok
        ? res.logged_in
          ? 'Zuperior bridge connected & logged in'
          : 'Zuperior bridge running (waiting for login)'
        : res.error || 'Zuperior bridge offline',
      !res.ok
    );
  }

  async function handleTestZuperior() {
    const res = await apiFetch('/api/zuperior/test', 'POST');
    if (res.ok) {
      const f = res.fields_filled || {};
      showToast(`Dry-run OK: Vol=${f.volume}, SL=${f.stop_loss}, TP=${f.take_profit}. Screenshot saved.`);
    } else {
      showToast(res.error || 'Zuperior ticket test failed', true);
    }
  }

  async function handleRefreshSignals() {
    const res = await apiFetch('/api/signals?limit=100');
    setSignals(res.signals || []);
  }

  async function handleRunBacktest(symbol, days) {
    const res = await apiFetch('/api/backtest', 'POST', { symbol, days });
    if (!res.ok) {
      showToast(res.error || 'Backtest failed', true);
      return null;
    }
    return res.report;
  }

  return (
    <>
      <TopBar
        status={status}
        scanning={scanning}
        onStart={handleStart}
        onStop={handleStop}
        onScan={handleScan}
        onTestTelegram={handleTestTelegram}
      />

      <main className="container">
        <SessionStrip />
        <SummaryStrip status={status} config={config} signalCount={signals.length} />
        <MarketGrid markets={markets} />

        <section className="workspace">
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', minWidth: 0 }}>
            <div className="panel">
              <div className="panel-header">
                <div className="tabs">
                  <button
                    className={`tab ${activeTab === 'signals' ? 'active' : ''}`}
                    onClick={() => setActiveTab('signals')}
                  >
                    Signals &amp; executions
                  </button>
                  <button
                    className={`tab ${activeTab === 'backtest' ? 'active' : ''}`}
                    onClick={() => setActiveTab('backtest')}
                  >
                    Walk-forward backtest
                  </button>
                </div>

                {activeTab === 'signals' && (
                  <div className="filters">
                    <select value={symFilter} onChange={(e) => setSymFilter(e.target.value)}>
                      <option value="ALL">All assets</option>
                      <option value="BTCUSDT">Bitcoin (BTCUSDm)</option>
                      <option value="ETHUSDT">Ethereum (ETHUSDm)</option>
                      <option value="PAXGUSDT">Gold (XAUUSDm)</option>
                      <option value="USTEC">Nasdaq (USTECm)</option>
                    </select>
                    <select value={dirFilter} onChange={(e) => setDirFilter(e.target.value)}>
                      <option value="ALL">All directions</option>
                      <option value="BUY">BUY / LONG</option>
                      <option value="SELL">SELL / SHORT</option>
                    </select>
                    <button className="btn btn-sm" onClick={handleRefreshSignals}>
                      Refresh
                    </button>
                  </div>
                )}
              </div>

              {activeTab === 'signals' ? (
                <SignalsTable signals={signals} symFilter={symFilter} dirFilter={dirFilter} onCopyToast={showToast} />
              ) : (
                <BacktestPanel onRunBacktest={handleRunBacktest} />
              )}
            </div>

            <TelemetryConsole logs={logs} onClear={() => setLogs([])} />
          </div>

          <ConfigStudio
            config={config}
            onSave={handleSaveConfig}
            onSendSample={handleSendSample}
            onOpenZuperior={handleOpenZuperior}
            onCheckZuperior={handleCheckZuperior}
            onTestZuperior={handleTestZuperior}
          />
        </section>
      </main>

      {toast && (
        <div className="toast" style={{ borderColor: toast.isError ? 'var(--red)' : 'var(--accent)' }}>
          {toast.message}
        </div>
      )}
    </>
  );
}
