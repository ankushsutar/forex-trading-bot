import React, { useEffect, useRef } from 'react';

export default function TelemetryConsole({ logs, onClear }) {
  const boxRef = useRef(null);

  useEffect(() => {
    if (boxRef.current) {
      boxRef.current.scrollTop = boxRef.current.scrollHeight;
    }
  }, [logs]);

  return (
    <section className="panel">
      <div className="panel-header">
        <strong style={{ fontSize: '12px' }}>Engine telemetry console</strong>
        <button className="btn btn-sm" onClick={onClear}>
          Clear
        </button>
      </div>
      <div className="log-box" ref={boxRef}>
        {logs.map((entry, idx) => (
          <div key={idx} className={`log-line log-${entry.level || 'INFO'}`}>
            {entry.message}
          </div>
        ))}
      </div>
    </section>
  );
}
