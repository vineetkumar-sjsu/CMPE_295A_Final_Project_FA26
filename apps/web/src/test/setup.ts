import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { setUnauthorizedHandler } from "../api/client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  setUnauthorizedHandler(null);
  document.cookie = "am_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
});
