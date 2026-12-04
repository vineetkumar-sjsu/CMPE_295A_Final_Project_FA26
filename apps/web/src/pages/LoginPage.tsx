import { useState, type FormEvent } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router";

import { fieldErrorMap } from "../api/errors";
import { ErrorBanner } from "../components/ErrorBanner";
import { TextField } from "../components/Field";
import { PublicLayout } from "../components/Layout";
import { Button, Spinner } from "../components/ui";
import { homePathFor, useLogin, useMe } from "../features/auth/hooks";
import { safeNext } from "../lib/misc";

export function LoginPage() {
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const me = useMe();
  const login = useLogin();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  if (me.isPending) return <Spinner />;
  if (me.data) return <Navigate to={next ?? homePathFor(me.data)} replace />;

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    login.mutate(
      { email, password },
      { onSuccess: (data) => navigate(next ?? homePathFor(data.user), { replace: true }) },
    );
  }

  const errors = fieldErrorMap(login.error);
  const signupHref = next ? `/signup?next=${encodeURIComponent(next)}` : "/signup";

  return (
    <PublicLayout>
      <h1 className="mb-4 text-xl font-semibold text-gray-950">Sign in</h1>
      <ErrorBanner error={login.error} />
      <form onSubmit={onSubmit} noValidate>
        <TextField
          label="Email"
          type="email"
          name="email"
          autoComplete="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          error={errors.email}
        />
        <TextField
          label="Password"
          type="password"
          name="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          error={errors.password}
        />
        <Button type="submit" variant="primary" className="w-full" disabled={login.isPending}>
          {login.isPending ? "Signing in…" : "Sign in"}
        </Button>
      </form>
      <p className="mt-4 text-center text-sm text-gray-800">
        New here?{" "}
        <Link to={signupHref} className="font-medium text-blue-800 underline">
          Create an account
        </Link>
      </p>
    </PublicLayout>
  );
}
