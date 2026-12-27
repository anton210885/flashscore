import { CHANGELOG } from '../changelog'

const KIND = { neu: 'Neu', besser: 'Besser', fix: 'Behoben' }
const fmtDate = (d) => d.split('-').reverse().join('.')

export default function Changelog() {
  return (
    <div className="cl">
      {CHANGELOG.map((v, i) => (
        <section key={v.version} className="cl-version">
          <h2>
            Version {v.version}
            {i === 0 ? <span className="cl-current">aktuell</span> : null}
            <time dateTime={v.date}>{fmtDate(v.date)}</time>
          </h2>
          <p>{v.title}</p>
          <ul>
            {v.items.map(([kind, text]) => (
              <li key={text}>
                <span className={`cl-kind cl-kind--${kind}`}>{KIND[kind]}</span>
                <span>{text}</span>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}
