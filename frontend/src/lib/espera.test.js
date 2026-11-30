import { afterEach, describe, expect, it, vi } from "vitest";
import { ESPERA_MAXIMA_MS, listarCategorias } from "./api";

// fetch que nunca responde y solo termina si se aborta
const colgado = (_url, { signal }) =>
  new Promise((_, rechazar) => {
    const abortar = () => rechazar(Object.assign(new Error("abortado"), { name: "AbortError" }));
    if (signal.aborted) abortar();
    else signal.addEventListener("abort", abortar);
  });

describe("tiempo máximo de espera de la API", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("avisa si el servidor no responde", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", vi.fn(colgado));
    const resultado = expect(listarCategorias()).rejects.toMatchObject({ name: "ApiError", message: expect.stringContaining("tardó demasiado") });
    await vi.advanceTimersByTimeAsync(ESPERA_MAXIMA_MS);
    await resultado;
  });

  it("respeta la cancelación de la pantalla", async () => {
    vi.stubGlobal("fetch", vi.fn(colgado));
    const control = new AbortController();
    const resultado = expect(listarCategorias(control.signal)).rejects.toMatchObject({ name: "AbortError" });
    control.abort();
    await resultado;
  });
});
