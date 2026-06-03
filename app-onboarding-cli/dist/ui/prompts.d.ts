import type { AppModel } from '../types/index.js';
export declare function promptAppName(): Promise<string>;
export declare function promptModel(): Promise<AppModel>;
export declare function promptDescription(): Promise<string>;
export declare function promptServiceTreeSearch(): Promise<string>;
export declare function promptSelectFromList(message: string, choices: Array<{
    value: string;
    name: string;
}>): Promise<string>;
export declare function promptInput(message: string): Promise<string>;
export declare function promptConfirm(message: string): Promise<boolean>;
//# sourceMappingURL=prompts.d.ts.map