import React, { useState } from 'react';

export default function SignalsTable({ signals, symFilter, dirFilter, onCopyToast }) {
  const [selected, setSelected] = useState(null);

  const filtered = (signals || [])
    .filter((s) => {
      if (symFilter !== 'ALL' && s.symbol !== symFilter) return false;
      if (dirFilter !== 'ALL' && s.direction !== dirFilter) return false;
      return true;
    })
    .slice(0, 8);

  function copyTicket(s, e) {
    e.stopPropagation();
    const text = `${s.primary_mt5 || s.symbol} ${s.direction} | Entry: ${s.entry_price} | SL: ${s.stop_loss} | TP1 (75%): ${s.take_profit_1} | TP2 (25%): ${s.take_profit_2} | Qty: ${s.quantity}`;
    navigator.clipboard?.writeText(text);
    if (onCopyToast) onCopyToast(`Copied ${s.primary_mt5 || s.symbol} ${s.direction} trade ticket`);
  }

  return (
    <div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Time (UTC)</th>
              <th>Asset / MT5</th>
              <th>Action</th>
              <th>Entry</th>
              <th>Stop loss</th>
              <th>TP 1 (75%)</th>
              <th>TP 2 (25%)</th>
              <th>Qty</th>
              <th>Risk ($)</th>
              <th>Ticket</th>
            </tr>
          </thead>
          <tbody>
            {!filtered.length ? (
              <tr>
                <td colSpan="10" style={{ textAlign: 'center', color: 'var(--muted)', padding: '28px' }}>
                  No signals match current filters.
                </td>
              </tr>
            ) : (
              filtered.map((s, idx) => {
                const isBuy = s.direction === 'BUY';
                const ts = String(s.timestamp || '').replace('T', ' ').slice(0, 19);
                const isActive = selected && (selected.client_order_id || selected.id) === (s.client_order_id || s.id);
                return (
                  <tr
                    key={s.client_order_id || s.id || idx}
                    onClick={() => setSelected(isActive ? null : s)}
                    style={{ cursor: 'pointer', background: isActive ? 'rgba(217,155,38,0.06)' : undefined }}
                  >
                    <td className="mono" style={{ color: 'var(--muted)', fontSize: '12px' }}>
                      {ts}
                    </td>
                    <td>
                      <strong>{s.asset_name || s.symbol}</strong>{' '}
                      <span className="mono" style={{ color: 'var(--accent)', fontSize: '11px' }}>
                        {s.primary_mt5 || ''}
                      </span>
                    </td>
                    <td>
                      <span className={`badge ${isBuy ? 'badge-bull' : 'badge-bear'}`}>{s.direction}</span>
                    </td>
                    <td className="mono">${Number(s.entry_price).toLocaleString('en-US', { minimumFractionDigits: 2 })}</td>
                    <td className="mono" style={{ color: 'var(--red)' }}>
                      ${Number(s.stop_loss).toLocaleString('en-US', { minimumFractionDigits: 2 })}
                    </td>
                    <td className="mono" style={{ color: 'var(--green)' }}>
                      ${Number(s.take_profit_1).toLocaleString('en-US', { minimumFractionDigits: 2 })}{' '}
                      <small>(1:{s.risk_reward_ratio || 2.5})</small>
                    </td>
                    <td className="mono">${Number(s.take_profit_2).toLocaleString('en-US', { minimumFractionDigits: 2 })}</td>
                    <td className="mono">{s.quantity}</td>
                    <td className="mono">${Number(s.dollar_risk).toFixed(2)}</td>
                    <td>
                      <button className="btn btn-sm" onClick={(e) => copyTicket(s, e)}>
                        Copy
                      </button>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {selected && (
        <div className="signal-inspector">
          <div className="inspector-head">
            <div>
              <strong>
                {selected.asset_name || selected.symbol} ({selected.primary_mt5 || selected.symbol}) — {selected.direction}
              </strong>
              <span className="mono" style={{ marginLeft: '10px', fontSize: '11px', color: 'var(--muted)' }}>
                {selected.order_status} • {selected.environment}
              </span>
            </div>
            <button className="btn btn-sm" onClick={() => setSelected(null)}>
              Close
            </button>
          </div>
          <div className="inspector-grid mono">
            <div>
              <span className="muted-lbl">Stop distance</span>
              <strong>
                ${Math.abs(selected.entry_price - selected.stop_loss).toFixed(2)} (
                {((Math.abs(selected.entry_price - selected.stop_loss) / selected.entry_price) * 100).toFixed(2)}%)
              </strong>
            </div>
            <div>
              <span className="muted-lbl">Notional exposure</span>
              <strong>${Number(selected.notional_value || 0).toLocaleString('en-US', { minimumFractionDigits: 2 })}</strong>
            </div>
            <div>
              <span className="muted-lbl">Est. round-trip fee (0.07%)</span>
              <strong>${(Number(selected.notional_value || 0) * 0.0007).toFixed(2)}</strong>
            </div>
            <div>
              <span className="muted-lbl">Scale-out plan</span>
              <strong>75% @ TP1 / 25% Runner (SL → +0.25R)</strong>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
