/**
 * React Native bridge for the native Veritas iOS and Android SDKs.
 *
 * The bridge deliberately has no capture UI. The native module owns camera
 * permission, capture, uploads, and the challenge loop; this package only
 * provides the same lifecycle event contract as `frontend/public/veritas.js`.
 * See ../../README-contract.md for the source-of-truth event table.
 */

export const VERSION = "0.1.0";

export type EventType = "ready" | "step" | "completed" | "error";

export interface EventPayloadMap {
  ready: { status: string };
  step: { name: string };
  completed: { status: string };
  error: { code: string };
}

export type EventPayload = EventPayloadMap[EventType];

export type VeritasEvent = {
  [Type in EventType]: { type: Type } & EventPayloadMap[Type];
}[EventType];

export type EventListener = <Type extends EventType>(
  type: Type,
  payload: EventPayloadMap[Type],
) => void;

export interface NativeStartOptions {
  token: string;
  baseURL: string;
  /** Launch the bundled native coordinator after bootstrap (example hosts). */
  autoCapture?: boolean;
}

/**
 * The small native-module surface consumed by the JS bridge.
 *
 * `NativeEventEmitter` subscribes through the module's addListener/remove-
 * Listeners methods on React Native. The methods are optional here so the
 * same protocol can be exercised in a Node test with a tiny fake module.
 */
export interface NativeVeritasModule {
  start(options: NativeStartOptions): void | Promise<void>;
  stop?(): void | Promise<void>;
  addListener?(eventName: string, listener?: (event: unknown) => void): void | Subscription;
  removeListeners?(count: number): void;
}

export interface Subscription {
  remove(): void;
}

export interface VeritasHandle {
  /** Stop native capture and remove all event listeners. Safe to call twice. */
  unmount(): void;
  /** Alias for unmount(), useful when code shares a start() handle with Web. */
  stop(): void;
  /** Resolves when the native start call has been accepted. */
  started: Promise<void>;
}

export interface MountOptions {
  /** Session token from the last path segment of POST /v1/sessions.url. */
  token?: string;
  /** Web-SDK-compatible session URL; token/baseURL are derived from it. */
  url?: string;
  /** Origin hosting the /j/* journey endpoints. Required with token. */
  baseURL?: string;
  onComplete?: (payload: EventPayloadMap["completed"]) => void;
  onError?: (payload: EventPayloadMap["error"]) => void;
  /** Same callback shape as Veritas.mount() in the Web SDK. */
  onEvent?: EventListener;
  /** Internal escape hatch for host tests; omitted in production. */
  nativeModule?: NativeVeritasModule;
  /** Example-only opt-in that opens the native capture coordinator. */
  autoCapture?: boolean;
}

interface NativeEventEmitter {
  addListener(eventName: string, listener: (event: unknown) => void): Subscription;
}

interface ReactNativeRuntime {
  NativeModules?: Record<string, NativeVeritasModule | undefined>;
  NativeEventEmitter?: new (module: NativeVeritasModule) => NativeEventEmitter;
}

const NATIVE_EVENT = "VeritasEvent";
let testNativeModule: NativeVeritasModule | undefined;

/**
 * Register a fake native module for package tests. Applications should never
 * call this; the bridge resolves NativeModules.VeritasNative automatically.
 */
export function setNativeModuleForTesting(module: NativeVeritasModule | undefined): void {
  testNativeModule = module;
}

function reactNative(): ReactNativeRuntime | undefined {
  try {
    // Keep React Native optional at build/test time. This package is consumed
    // by a RN host, but the event normalizer can be unit-tested under Node.
    const runtime = require("react-native") as ReactNativeRuntime;
    return runtime;
  } catch {
    return undefined;
  }
}

function nativeModule(options: MountOptions): NativeVeritasModule | undefined {
  if (options.nativeModule) return options.nativeModule;
  if (testNativeModule) return testNativeModule;
  const runtime = reactNative();
  return runtime?.NativeModules?.VeritasNative ?? runtime?.NativeModules?.VeritasNativeModule;
}

function eventEmitter(module: NativeVeritasModule): NativeEventEmitter | undefined {
  const runtime = reactNative();
  if (runtime?.NativeEventEmitter) {
    return new runtime.NativeEventEmitter(module);
  }
  // A fake module (and non-RN hosts embedding the contract tests) may expose
  // the emitter directly. On-device RN uses NativeEventEmitter above.
  return typeof module.addListener === "function"
    ? (module as NativeVeritasModule & NativeEventEmitter)
    : undefined;
}

function stringValue(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

function normalizeEvent(value: unknown): VeritasEvent | undefined {
  if (!value || typeof value !== "object") return undefined;
  const raw = value as Record<string, unknown>;
  const type = stringValue(raw.type);
  if (!type || !(["ready", "step", "completed", "error"] as string[]).includes(type)) {
    return undefined;
  }

  // Both native implementations emit { type, ...payload }. Accept a nested
  // payload as well so an existing RN event module can be adopted without
  // changing the native capture code.
  const nested = raw.payload && typeof raw.payload === "object"
    ? (raw.payload as Record<string, unknown>)
    : raw;
  switch (type) {
    case "ready": {
      const status = stringValue(nested.status);
      return status === undefined ? undefined : { type, status };
    }
    case "step": {
      const name = stringValue(nested.name);
      return name === undefined ? undefined : { type, name };
    }
    case "completed": {
      const status = stringValue(nested.status);
      return status === undefined ? undefined : { type, status };
    }
    case "error": {
      const code = stringValue(nested.code);
      return code === undefined ? undefined : { type, code };
    }
  }
}

function tokenAndBaseURL(options: MountOptions): NativeStartOptions | undefined {
  if (options.token?.trim()) {
    if (options.baseURL?.trim()) {
      return {
        token: options.token.trim(),
        baseURL: options.baseURL.replace(/\/$/, ""),
        ...(options.autoCapture ? { autoCapture: true } : {}),
      };
    }
    return undefined;
  }
  if (!options.url?.trim()) return undefined;
  try {
    const parsed = new URL(options.url);
    const token = parsed.pathname.split("/").filter(Boolean).pop();
    if (!token) return undefined;
    return { token, baseURL: parsed.origin, ...(options.autoCapture ? { autoCapture: true } : {}) };
  } catch {
    return undefined;
  }
}

function microtask(callback: () => void): void {
  Promise.resolve().then(callback);
}

function mountInternal(options: MountOptions): VeritasHandle {
  const module = nativeModule(options);
  const startOptions = tokenAndBaseURL(options);
  let removed = false;
  let subscription: Subscription | undefined;

  const emit = (event: VeritasEvent): void => {
    if (removed) return;
    if (event.type === "completed") options.onComplete?.({ status: event.status });
    if (event.type === "error") options.onError?.({ code: event.code });
    if (event.type === "ready") options.onEvent?.(event.type, { status: event.status });
    if (event.type === "step") options.onEvent?.(event.type, { name: event.name });
    if (event.type === "completed") options.onEvent?.(event.type, { status: event.status });
    if (event.type === "error") options.onEvent?.(event.type, { code: event.code });
  };

  if (!startOptions || !module) {
    microtask(() => emit({ type: "error", code: "unavailable" }));
    return {
      unmount: () => { removed = true; },
      stop: () => { removed = true; },
      started: Promise.resolve(),
    };
  }

  let emitter: NativeEventEmitter | undefined;
  try {
    emitter = eventEmitter(module);
  } catch {
    microtask(() => emit({ type: "error", code: "unavailable" }));
    return {
      unmount: () => { removed = true; },
      stop: () => { removed = true; },
      started: Promise.resolve(),
    };
  }
  if (!emitter) {
    microtask(() => emit({ type: "error", code: "unavailable" }));
    return {
      unmount: () => { removed = true; },
      stop: () => { removed = true; },
      started: Promise.resolve(),
    };
  }

  try {
    subscription = emitter.addListener(NATIVE_EVENT, (value) => {
      const event = normalizeEvent(value);
      if (event) emit(event);
    });
  } catch {
    microtask(() => emit({ type: "error", code: "unavailable" }));
    return {
      unmount: () => { removed = true; },
      stop: () => { removed = true; },
      started: Promise.resolve(),
    };
  }

  let started: Promise<void>;
  try {
    started = Promise.resolve(module.start(startOptions));
  } catch (error) {
    started = Promise.reject(error);
  }
  // Native start failures are lifecycle errors, not uncaught JS exceptions.
  // The Web SDK reports the equivalent as { code: "unavailable" }.
  started = started.catch(() => {
    emit({ type: "error", code: "unavailable" });
  });

  const unmount = (): void => {
    if (removed) return;
    removed = true;
    subscription?.remove();
    subscription = undefined;
    try {
      const stop = module.stop?.();
      if (stop && typeof (stop as Promise<void>).catch === "function") {
        void (stop as Promise<void>).catch(() => undefined);
      }
    } catch {
      // Stopping is best-effort: the native module owns its camera cleanup.
    }
  };

  return { unmount, stop: unmount, started };
}

export class VeritasSDK {
  public readonly token: string;
  public readonly baseURL?: string;

  constructor(token: string, baseURL?: string) {
    this.token = token;
    this.baseURL = baseURL;
  }

  mount(options: Omit<MountOptions, "token"> = {}): VeritasHandle {
    return mountInternal({ ...options, token: this.token, baseURL: options.baseURL ?? this.baseURL });
  }

  start(options: Omit<MountOptions, "token"> = {}): VeritasHandle {
    return this.mount(options);
  }
}

/** Web-SDK-shaped top-level API for hosts that do not need a class instance. */
export function mount(options: MountOptions): VeritasHandle {
  return mountInternal(options);
}

/** Alias for mount() so native-oriented code can use start() terminology. */
export function start(options: MountOptions): VeritasHandle {
  return mount(options);
}

export const Veritas = { mount, start };
