import { useState, type FormEvent } from "react";
import { api } from "../api";
import { useAction } from "../useAction";
import { ErrorText } from "./ErrorText";

interface Props {
  notice: string | null;
  onLogin: () => void;
}

export function AuthForm({ notice, onLogin }: Props) {
  const [registering, setRegistering] = useState(false);
  const { busy, error, run, clearError } = useAction();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const email = String(form.get("email"));
    const password = String(form.get("password"));
    run(async () => {
      if (registering) await api.register(email, password);
      await api.login(email, password);
      onLogin();
    });
  }

  return (
    <section className="auth">
      <h2>{registering ? "Create your account" : "Log in"}</h2>
      {notice && <p role="status">{notice}</p>}
      <form onSubmit={submit}>
        <label>
          Email
          <input name="email" type="email" autoComplete="email" required />
        </label>
        <label>
          {registering ? "Password (at least 8 characters)" : "Password"}
          <input
            name="password"
            type="password"
            minLength={registering ? 8 : undefined}
            autoComplete={registering ? "new-password" : "current-password"}
            required
          />
        </label>
        <ErrorText message={error} />
        <button disabled={busy}>{registering ? "Create account" : "Log in"}</button>
      </form>
      <p className="switch">
        {registering ? "Already have an account?" : "New to MeetMind?"}{" "}
        <button
          type="button"
          className="link"
          onClick={() => {
            clearError();
            setRegistering(!registering);
          }}
        >
          {registering ? "Log in instead" : "Create an account"}
        </button>
      </p>
    </section>
  );
}
