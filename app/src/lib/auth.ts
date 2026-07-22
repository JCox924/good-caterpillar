/**
 * SWA built-in auth helpers.
 *
 * SWA exposes the current identity at /.auth/me and login/logout under
 * /.auth/login/{provider} and /.auth/logout. The `swa start` emulator serves
 * the same endpoints with a mock login page, so this works identically in local
 * dev and in production.
 */

export interface ClientPrincipal {
  userId: string;
  userDetails: string;
  identityProvider: string;
  userRoles: string[];
}

export const LOGIN_URL = "/.auth/login/github?post_login_redirect_uri=/";
export const LOGOUT_URL = "/.auth/logout?post_logout_redirect_uri=/";

/** Read the signed-in user, or null if anonymous. */
export async function getMe(): Promise<ClientPrincipal | null> {
  try {
    const res = await fetch("/.auth/me", { headers: { accept: "application/json" } });
    if (!res.ok) return null;
    const body = (await res.json()) as { clientPrincipal: ClientPrincipal | null };
    return body.clientPrincipal ?? null;
  } catch {
    return null;
  }
}

/** Send the browser to the GitHub login flow. */
export function goToLogin(): void {
  window.location.assign(LOGIN_URL);
}

/**
 * A best-effort display name. GitHub populates userDetails with the login
 * handle; fall back to that, then to a generic label.
 */
export function displayName(user: ClientPrincipal): string {
  return user.userDetails || "Signed in";
}
