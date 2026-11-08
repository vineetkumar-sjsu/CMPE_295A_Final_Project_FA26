import { useState, type FormEvent } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router";

import { fieldErrorMap, isApiError } from "../api/errors";
import { ErrorBanner } from "../components/ErrorBanner";
import { TextField } from "../components/Field";
import { PublicLayout } from "../components/Layout";
import { Button, Spinner } from "../components/ui";
import { homePathFor, useMe, useSignup } from "../features/auth/hooks";
import { safeNext } from "../lib/misc";

type SignupRole = "buyer" | "developer";

export const MIN_PASSWORD = 10;

export function SignupPage() {
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const me = useMe();
  const signup = useSignup();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [roles, setRoles] = useState<SignupRole[]>(["buyer"]);
  const [inviteCode, setInviteCode] = useState("");
  const [showInvite, setShowInvite] = useState(false);
  const [clientErrors, setClientErrors] = useState<Record<string, string>>({});

  if (me.isPending) return <Spinner />;
  if (me.data) return <Navigate to={next ?? homePathFor(me.data)} replace />;

  function toggleRole(role: SignupRole, checked: boolean) {
    setRoles((current) =>
      checked ? [...new Set([...current, role])] : current.filter((r) => r !== role),
    );
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    const errors: Record<string, string> = {};
    if (!email.includes("@")) errors.email = "Enter a valid email address.";
    if (!displayName.trim()) errors.display_name = "Enter a display name.";
    if (password.length < MIN_PASSWORD)
      errors.password = `Use at least ${MIN_PASSWORD} characters.`;
    if (roles.length === 0) errors.roles = "Choose at least one role.";
    setClientErrors(errors);
    if (Object.keys(errors).length) return;
    signup.mutate(
      {
        email,
        display_name: displayName.trim(),
        password,
        roles: (["buyer", "developer"] as const).filter((r) => roles.includes(r)),
        invite_code: showInvite ? inviteCode : null,
      },
      {
        onSuccess: (data) => navigate(next ?? homePathFor(data.user), { replace: true }),
        onError: (error) => {
          if (isApiError(error, "INVITE_REQUIRED")) setShowInvite(true);
        },
      },
    );
  }

  const server = fieldErrorMap(signup.error);
  if (isApiError(signup.error, "EMAIL_TAKEN")) server.email = signup.error.message;
  if (isApiError(signup.error, "INVITE_REQUIRED") && inviteCode)
    server.invite_code = signup.error.message;
  const errors = { ...server, ...clientErrors };
  const bannerError =
    isApiError(signup.error, "EMAIL_TAKEN") || isApiError(signup.error, "INVITE_REQUIRED")
      ? null
      : signup.error;
  const loginHref = next ? `/login?next=${encodeURIComponent(next)}` : "/login";

  return (
    <PublicLayout>
      <h1 className="mb-4 text-xl font-semibold text-gray-950">Create your account</h1>
      <ErrorBanner error={bannerError} />
      <form onSubmit={onSubmit} noValidate>
        <TextField
          label="Email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          error={errors.email}
        />
        <TextField
          label="Display name"
          autoComplete="name"
          required
          value={displayName}
          onChange={(e) => setDisplayName(e.target.value)}
          error={errors.display_name}
        />
        <TextField
          label="Password"
          type="password"
          autoComplete="new-password"
          required
          minLength={MIN_PASSWORD}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          error={errors.password}
          help={`At least ${MIN_PASSWORD} characters.`}
        />
        <fieldset className="mb-4" aria-describedby={errors.roles ? "roles-error" : undefined}>
          <legend className="mb-1 text-sm font-medium text-gray-900">I want to</legend>
          <label className="flex items-center gap-2 text-sm text-gray-900">
            <input
              type="checkbox"
              checked={roles.includes("buyer")}
              onChange={(e) => toggleRole("buyer", e.target.checked)}
            />
            Buyer: install and run agents
          </label>
          <label className="mt-1 flex items-center gap-2 text-sm text-gray-900">
            <input
              type="checkbox"
              checked={roles.includes("developer")}
              onChange={(e) => toggleRole("developer", e.target.checked)}
            />
            Developer: publish agents
          </label>
          {errors.roles && (
            <p id="roles-error" className="mt-1 text-sm text-red-800">
              {errors.roles}
            </p>
          )}
        </fieldset>
        {showInvite && (
          <TextField
            label="Invite code"
            required
            value={inviteCode}
            onChange={(e) => setInviteCode(e.target.value)}
            error={errors.invite_code}
            help="Sign-up currently needs an invite code."
          />
        )}
        <Button type="submit" variant="primary" className="w-full" disabled={signup.isPending}>
          {signup.isPending ? "Creating account…" : "Create account"}
        </Button>
      </form>
      <p className="mt-4 text-center text-sm text-gray-800">
        Already have an account?{" "}
        <Link to={loginHref} className="font-medium text-blue-800 underline">
          Sign in
        </Link>
      </p>
    </PublicLayout>
  );
}
