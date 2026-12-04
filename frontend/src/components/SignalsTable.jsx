import React from 'react';

export default function SignalsTable({ signals, symFilter, dirFilter }) {
  const filtered = (signals || []).filter((s) => {
    if (symFilter !== 'ALL' && s.symbol !== symFilter) return false;
    if (dirFilter !== 'ALL' && s.direction !== dirFilter) return false;
    return true;
  });

  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Time (UTC)</th>
            <th>Asset / MT5</th>
            <th>Action</th>
            <th>Entry</th>
            <th>Stop loss</th>
            <th>TP 1 (R:R)</th>
            <th>TP 2</th>
            <th>Qty</th>
            <th>Risk ($)</th>
            <th>Status</th>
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
              return (
                <tr key={s.client_order_id || s.id || idx}>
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
                    <span className="badge badge-range">{s.order_status}</span>
                  </td>
                </tr>
              );
            })
          )}
        </tbody>
      </table>
    </div>
  );
}
