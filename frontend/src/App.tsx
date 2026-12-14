import { useEffect, useState } from "react";
import { clearToken, isLoggedIn, setSessionExpiredHandler } from "./api";
import { AuthForm } from "./components/AuthForm";
import { Dashboard } from "./components/Dashboard";

export function App() {
  const [loggedIn, setLoggedIn] = useState(isLoggedIn);
  const [notice, setNotice] = useState<string | null>(null);

  function logOut(message: string | null) {
    clearToken();
    setNotice(message);
    setLoggedIn(false);
  }

  useEffect(() => {
    setSessionExpiredHandler(() => logOut("Your session has expired. Log in again."));
  }, []);

  return (
    <>
      <header>
        <h1>MeetMind</h1>
        {loggedIn && (
          <button className="plain" onClick={() => logOut(null)}>
            Log out
          </button>
        )}
      </header>
      <main>
        {loggedIn ? (
          <Dashboard />
        ) : (
          <AuthForm notice={notice} onLogin={() => setLoggedIn(true)} />
        )}
      </main>
    </>
  );
}
