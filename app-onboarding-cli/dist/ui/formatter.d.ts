import type { OutputFormat, OnboardingStatusResponse } from '../types/index.js';
export declare function outputResult(data: unknown, format: OutputFormat, textRenderer: () => string): void;
export declare function renderStatus(status: OnboardingStatusResponse, format: OutputFormat): void;
/** Convert a NextAction to a CLI command string */
export declare function nextActionToCommand(action: {
    type: string;
    target: string;
    ring?: string;
    description?: string;
}, id: string): string;
//# sourceMappingURL=formatter.d.ts.map