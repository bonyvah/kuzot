import { Link } from "react-router";

import { useAuth } from "../../auth/AuthProvider";
import { Logo } from "../../components/Logo";

const SECTIONS = [
  { id: "features", label: "Features" },
  { id: "how", label: "How it works" },
  { id: "pricing", label: "Pricing" },
  { id: "faq", label: "FAQ" },
];

/**
 * Header shared by the public pages. On the landing page its links jump to
 * sections; elsewhere they load the landing page at that section.
 */
export function LandingHeader({ onLanding = false }: { onLanding?: boolean }) {
  const { state } = useAuth();
  const signedIn = state.status === "authenticated";

  return (
    <header className="landing__bar">
      <div className="landing__wrap landing__bar-inner">
        <Link to="/" aria-label="Kuzot home">
          <Logo />
        </Link>
        <nav className="landing__nav" aria-label="Sections">
          {SECTIONS.map((s) =>
            onLanding ? (
              <a key={s.id} href={`#${s.id}`}>
                {s.label}
              </a>
            ) : s.id === "pricing" ? (
              <Link key={s.id} to="/pricing" aria-current="page">
                {s.label}
              </Link>
            ) : (
              <Link key={s.id} to={`/#${s.id}`}>
                {s.label}
              </Link>
            ),
          )}
        </nav>
        <div className="landing__bar-actions">
          {signedIn ? (
            <Link to="/" className="landing__btn">
              Open Kuzot
            </Link>
          ) : (
            <>
              <Link to="/signin" className="landing__link">
                Sign in
              </Link>
              <Link to="/signup" className="landing__btn">
                Get started
              </Link>
            </>
          )}
        </div>
      </div>
    </header>
  );
}

export function LandingFooter() {
  return (
    <footer className="landing__footer">
      <div className="landing__wrap landing__footer-inner">
        <Logo />
        <nav aria-label="Footer">
          <Link to="/pricing">Pricing</Link>
          <Link to="/help">Help</Link>
          <Link to="/privacy">Privacy</Link>
          <Link to="/terms">Terms</Link>
        </nav>
        <span>© {new Date().getFullYear()} Kuzot</span>
      </div>
    </footer>
  );
}
