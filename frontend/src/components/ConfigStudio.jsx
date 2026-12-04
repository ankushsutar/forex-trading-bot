import React, { useEffect, useState } from 'react';

const PRESETS = [1000, 5000, 10000, 25000, 50000, 100000];
const ASSET_OPTIONS = [
  { value: 'BTCUSDT', label: 'Bitcoin (BTC)' },
  { value: 'ETHUSDT', label: 'Ethereum (ETH)' },
  { value: 'PAXGUSDT', label: 'Gold (XAU)' },
  { value: 'USTEC', label: 'Nasdaq (USTEC)' },
];

export default function ConfigStudio({ config, onSave, onSendSample, onOpenZuperior, onCheckZuperior, onTestZuperior }) {
  const [form, setForm] = useState({
    account_equity: 10000,
    risk_percent: 1.0,
    max_risk_usd: 500,
    min_rr_ratio: 2.5,
    tp1_rr_ratio: 2.5,
    tp2_rr_ratio: 4.0,
    max_daily_drawdown_percent: 3.0,
    max_open_positions: 3,
    execution_env: 'PAPER',
    enable_telegram: true,
    enable_zuperior_bridge: false,
    zuperior_dry_run: true,
    zuperior_terminal_url: 'https://trade.zuperior.com/terminal?accountId=20315234',
    active_symbols: ['BTCUSDT', 'ETHUSDT', 'PAXGUSDT', 'USTEC'],
  });

  useEffect(() => {
    if (config) {
      setForm({
        account_equity: config.account_equity ?? 10000,
        risk_percent: config.risk_percent ?? 1.0,
        max_risk_usd: config.max_risk_usd ?? 500,
        min_rr_ratio: config.min_rr_ratio ?? 2.5,
        tp1_rr_ratio: config.tp1_rr_ratio ?? 2.5,
        tp2_rr_ratio: config.tp2_rr_ratio ?? 4.0,
        max_daily_drawdown_percent: config.max_daily_drawdown_percent ?? 3.0,
        max_open_positions: config.max_open_positions ?? 3,
        execution_env: config.execution_env ?? 'PAPER',
        enable_telegram: !!config.enable_telegram,
        enable_zuperior_bridge: !!config.enable_zuperior_bridge,
        zuperior_dry_run: config.zuperior_dry_run !== undefined ? !!config.zuperior_dry_run : true,
        zuperior_terminal_url: config.zuperior_terminal_url || 'https://trade.zuperior.com/terminal?accountId=20315234',
        active_symbols: config.active_symbols || ['BTCUSDT', 'ETHUSDT', 'PAXGUSDT', 'USTEC'],
      });
    }
  }, [config]);

  function toggleSymbol(sym) {
    setForm((prev) => {
      const exists = prev.active_symbols.includes(sym);
      const next = exists ? prev.active_symbols.filter((s) => s !== sym) : [...prev.active_symbols, sym];
      return { ...prev, active_symbols: next };
    });
  }

  return (
    <aside className="panel">
      <div className="panel-header">
        <strong style={{ fontSize: '13px' }}>Configuration studio</strong>
        <span className="mono" style={{ fontSize: '11px', color: 'var(--accent)' }}>
          LIVE SYNC
        </span>
      </div>

      <div className="config-body">
        <div className="form-group">
          <label>
            <span>Account balance (USD)</span>
            <span className="mono" style={{ color: 'var(--accent)' }}>
              Sizes signals
            </span>
          </label>
          <input
            type="number"
            step="100"
            min="10"
            value={form.account_equity}
            onChange={(e) => setForm({ ...form, account_equity: parseFloat(e.target.value) || 0 })}
          />
          <div className="preset-row">
            {PRESETS.map((p) => (
              <span key={p} className="chip" onClick={() => setForm({ ...form, account_equity: p })}>
                ${p >= 1000 ? `${p / 1000}k` : p}
              </span>
            ))}
          </div>
        </div>

        <div className="form-row">
          <div className="form-group">
            <label>Risk % / trade</label>
            <input
              type="number"
              step="0.1"
              min="0.05"
              max="10"
              value={form.risk_percent}
              onChange={(e) => setForm({ ...form, risk_percent: parseFloat(e.target.value) || 0.1 })}
            />
          </div>
          <div className="form-group">
            <label>Max risk cap ($)</label>
            <input
              type="number"
              step="50"
              min="10"
              value={form.max_risk_usd}
              onChange={(e) => setForm({ ...form, max_risk_usd: parseFloat(e.target.value) || 10 })}
            />
          </div>
        </div>

        <div className="form-row">
          <div className="form-group">
            <label>Min R:R ratio</label>
            <input
              type="number"
              step="0.1"
              min="1.0"
              max="10"
              value={form.min_rr_ratio}
              onChange={(e) => setForm({ ...form, min_rr_ratio: parseFloat(e.target.value) || 1.0 })}
            />
          </div>
          <div className="form-group">
            <label>TP1 / TP2 R:R</label>
            <div style={{ display: 'flex', gap: '6px' }}>
              <input
                type="number"
                step="0.1"
                min="1.0"
                style={{ width: '50%' }}
                value={form.tp1_rr_ratio}
                onChange={(e) => setForm({ ...form, tp1_rr_ratio: parseFloat(e.target.value) || 1.0 })}
              />
              <input
                type="number"
                step="0.1"
                min="1.5"
                style={{ width: '50%' }}
                value={form.tp2_rr_ratio}
                onChange={(e) => setForm({ ...form, tp2_rr_ratio: parseFloat(e.target.value) || 1.5 })}
              />
            </div>
          </div>
        </div>

        <div className="form-row">
          <div className="form-group">
            <label>Max daily DD (%)</label>
            <input
              type="number"
              step="0.5"
              min="0.5"
              max="25"
              value={form.max_daily_drawdown_percent}
              onChange={(e) => setForm({ ...form, max_daily_drawdown_percent: parseFloat(e.target.value) || 1.0 })}
            />
          </div>
          <div className="form-group">
            <label>Max positions</label>
            <input
              type="number"
              step="1"
              min="1"
              max="20"
              value={form.max_open_positions}
              onChange={(e) => setForm({ ...form, max_open_positions: parseInt(e.target.value, 10) || 1 })}
            />
          </div>
        </div>

        <div className="form-group">
          <label>Execution mode</label>
          <select value={form.execution_env} onChange={(e) => setForm({ ...form, execution_env: e.target.value })}>
            <option value="PAPER">PAPER (Simulated execution + live signals)</option>
            <option value="LIVE">LIVE (Real order routing)</option>
          </select>
        </div>

        <div className="form-group">
          <label>Active assets</label>
          <div className="check-grid">
            {ASSET_OPTIONS.map((opt) => (
              <label className="check-item" key={opt.value}>
                <input
                  type="checkbox"
                  checked={form.active_symbols.includes(opt.value)}
                  onChange={() => toggleSymbol(opt.value)}
                />
                {opt.label}
              </label>
            ))}
          </div>
        </div>

        <div className="toggle-row">
          <span style={{ fontSize: '12px', fontWeight: 600 }}>Telegram signal alerts</span>
          <input
            type="checkbox"
            checked={form.enable_telegram}
            onChange={(e) => setForm({ ...form, enable_telegram: e.target.checked })}
            style={{ width: '18px', height: '18px', accentColor: 'var(--accent)' }}
          />
        </div>

        <div className="toggle-row">
          <span style={{ fontSize: '12px', fontWeight: 600 }}>Auto-trade Zuperior Web</span>
          <input
            type="checkbox"
            checked={form.enable_zuperior_bridge}
            onChange={(e) => setForm({ ...form, enable_zuperior_bridge: e.target.checked })}
            style={{ width: '18px', height: '18px', accentColor: 'var(--green)' }}
          />
        </div>

        <div className="toggle-row">
          <span style={{ fontSize: '12px', fontWeight: 600 }}>Zuperior dry-run (fill only)</span>
          <input
            type="checkbox"
            checked={form.zuperior_dry_run}
            onChange={(e) => setForm({ ...form, zuperior_dry_run: e.target.checked })}
            style={{ width: '18px', height: '18px', accentColor: 'var(--accent)' }}
          />
        </div>

        <div className="form-group">
          <label>Zuperior terminal URL</label>
          <input
            type="text"
            value={form.zuperior_terminal_url}
            onChange={(e) => setForm({ ...form, zuperior_terminal_url: e.target.value })}
          />
        </div>

        <div className="form-row">
          <button className="btn btn-sm" onClick={onOpenZuperior}>
            Open Zuperior browser
          </button>
          <button className="btn btn-sm" onClick={onCheckZuperior}>
            Check bridge
          </button>
        </div>
        <button className="btn btn-sm" style={{ width: '100%' }} onClick={onTestZuperior}>
          Test Zuperior ticket (dry-run 0.01 lot)
        </button>

        <button className="btn btn-accent" style={{ width: '100%' }} onClick={() => onSave(form)}>
          Save &amp; apply
        </button>
        <button className="btn" style={{ width: '100%' }} onClick={onSendSample}>
          Send sample signal (current balance)
        </button>
      </div>
    </aside>
  );
}
