declare module "react-native" {
  export const ScrollView: any;
  export const StyleSheet: { create<T extends Record<string, object>>(styles: T): T };
  export const Text: any;
  export const View: any;
}

declare module "react" {
  export function useEffect(effect: () => void | (() => void), deps?: unknown[]): void;
  export function useState<T>(initial: T): [T, (value: T | ((old: T) => T)) => void];
}

declare module "react/jsx-runtime" {
  export const jsx: any;
  export const jsxs: any;
  export const Fragment: any;
}

declare namespace JSX {
  interface IntrinsicElements { [element: string]: any }
}

declare const process: { env: Record<string, string | undefined> };
