import BrandMark from '@/components/brand/BrandMark';

/**
 * Frame shared by the sign-in screens, in the look of the iHub website: the form on the
 * left, an analytics image on the right (hidden on small screens).
 * Each page supplies its own <main> through <AuthPage>.
 */
export default function AuthLayout({ children }) {
  return (
    <div className="auth">
      <section className="auth__panel">
        <header className="auth__brand">
          <BrandMark size="lg" />
        </header>
        {children}
        <footer className="auth__tagline">University of Zambia · iHub Dynamic Analytics</footer>
      </section>
      <aside className="auth__visual" aria-hidden="true">
        <div className="auth__visual-text">
          <p className="auth__visual-title">
            <span className="auth__visual-light">One trusted view</span>
            <strong>of UNZA research.</strong>
          </p>
          <p className="auth__visual-lead">
            Publications from OpenAlex, ORCID, the institutional repository and UNZA journals, refreshed every week.
          </p>
        </div>
      </aside>
    </div>
  );
}
