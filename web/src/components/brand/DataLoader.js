const BARS = ['research', 'students', 'staff', 'learning', 'reporting'];

/**
 * The iHub website's loading mark: five domain-coloured bars rising in turn under a trend
 * line that draws itself. Pure CSS; with reduced motion the bars stand still.
 *
 * @param {string} label  The small line under the chart.
 */
export default function DataLoader({ label = 'IDA · loading data' }) {
  return (
    <div className="data-loader">
      <div className="data-loader__chart" aria-hidden="true">
        <div className="data-loader__bars">
          {BARS.map((domain, i) => (
            <span key={domain} style={{ '--c': `var(--c-${domain})`, '--i': i }} />
          ))}
        </div>
        <svg className="data-loader__line" viewBox="0 0 100 40" preserveAspectRatio="none">
          <path d="M4 34 L27 27 L50 21 L73 12 L96 5" pathLength={1} />
        </svg>
      </div>
      <span className="data-loader__label">{label}</span>
    </div>
  );
}
