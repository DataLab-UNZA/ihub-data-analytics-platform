import BrandMark from '@/components/brand/BrandMark';
import Partners from '@/components/brand/Partners';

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
        <footer className="auth__partners">
          <Partners />
        </footer>
      </section>
      <aside className="auth__visual" aria-hidden="true">
        <div className="auth__visual-text">
          <p className="auth__visual-title">
            <span className="auth__visual-light">One trusted view</span>
            <strong>of institutional data.</strong>
          </p>
        </div>
      </aside>
    </div>
  );
}
