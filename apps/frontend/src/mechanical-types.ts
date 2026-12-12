export type WorkWrite = (action: string, payload: Record<string, unknown>, message: string, after?: () => void) => void;
