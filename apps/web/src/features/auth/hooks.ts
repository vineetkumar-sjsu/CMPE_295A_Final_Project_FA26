import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import { ApiError } from "../../api/errors";
import type { Role, User } from "../../api/types";

export const meKey = ["me"] as const;

/** The signed-in user, or `null` when signed out (401). */
export function useMe() {
  return useQuery<User | null>({
    queryKey: meKey,
    queryFn: async () => {
      try {
        const data = await unwrap(api.GET("/api/v1/auth/me"));
        return data.user;
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
    staleTime: 60_000,
    retry: false,
  });
}

export function hasRole(user: User | null | undefined, role: Role): boolean {
  return !!user && user.roles.includes(role);
}

/** Landing page per role (08 §2 route `/`). */
export function homePathFor(user: User): string {
  if (user.roles.includes("buyer")) return "/marketplace";
  if (user.roles.includes("developer")) return "/developer";
  if (user.roles.includes("admin")) return "/admin";
  return "/marketplace";
}

export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { email: string; password: string }) =>
      unwrap(api.POST("/api/v1/auth/login", { body })),
    onSuccess: (data) => {
      qc.clear();
      qc.setQueryData(meKey, data.user);
    },
  });
}

export interface SignupInput {
  email: string;
  password: string;
  display_name: string;
  roles: ("buyer" | "developer")[];
  invite_code?: string | null;
}

export function useSignup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: SignupInput) => unwrap(api.POST("/api/v1/auth/signup", { body })),
    onSuccess: (data) => {
      qc.clear();
      qc.setQueryData(meKey, data.user);
    },
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/logout")),
    onSettled: () => {
      qc.clear();
      qc.setQueryData(meKey, null);
    },
  });
}
