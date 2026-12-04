import React, { useEffect, useState } from 'react';

function getSessionInfo(now) {
  const h = now.getUTCHours();
  const m = now.getUTCMinutes();
  const mins = h * 60 + m;

  const sessions = [
    { name: 'Asian', active: mins >= 0 && mins < 8 * 60, window: '00:00-08:00 UTC', focus: 'Range / Liquidity Build' },
    { name: 'London', active: mins >= 8 * 60 && mins < 16 * 60 + 30, window: '08:00-16:30 UTC', focus: 'Gold & FX Expansion' },
    { name: 'NY Overlap', active: mins >= 12 * 60 && mins < 16 * 60 + 30, window: '12:00-16:30 UTC', focus: 'Peak Gold Liquidity' },
    { name: 'US Cash Open', active: mins >= 14 * 60 + 30 && mins < 17 * 60, window: '14:30-17:00 UTC', focus: 'Nasdaq ORB Window' },
  ];
  return sessions;
}

export default function SessionStrip() {
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);

  const utcStr = now.toISOString().slice(11, 19) + ' UTC';
  const sessions = getSessionInfo(now);

  return (
    <section className="session-strip">
      <div className="session-clock mono">
        <span className="muted-lbl">Market Clock</span>
        <strong>{utcStr}</strong>
      </div>
      <div className="session-pills">
        {sessions.map((s) => (
          <div key={s.name} className={`session-item ${s.active ? 'active' : ''}`} title={`${s.window} • ${s.focus}`}>
            <span className="session-dot" />
            <span>{s.name}</span>
            <span className="mono session-win">{s.window}</span>
          </div>
        ))}
      </div>
    </section>
  );
}
