import { afterEach, describe, expect, it, vi } from "vitest";
import { api, repositoryName, setCsrf } from "./api";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  setCsrf("");
});

describe("API deployment paths", () => {
  it.each(["/", "/folio/"])("uses %s for API calls", async (base) => {
    vi.stubEnv("BASE_URL", base);
    const request = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ status: "ok" })),
    );
    vi.stubGlobal("fetch", request);
    setCsrf("test-csrf");

    await api("/auth/logout", { method: "POST", body: "{}" });

    expect(request).toHaveBeenCalledWith(
      `${base}api/auth/logout`,
      expect.objectContaining({
        method: "POST",
        credentials: "same-origin",
        headers: expect.objectContaining({ "X-CSRF-Token": "test-csrf" }),
      }),
    );
  });
});

describe("repository input", () => {
  it("normalizes a GitHub URL without accepting another host", () => {
    expect(repositoryName(" https://github.com/team/project.git ")).toBe(
      "team/project",
    );
    expect(repositoryName("team/project/")).toBe("team/project");
    expect(repositoryName("https://attacker.test/team/project")).toBe(
      "https://attacker.test/team/project",
    );
  });
});
