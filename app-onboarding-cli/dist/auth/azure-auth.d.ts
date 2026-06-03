export interface AuthConfig {
    tenantId: string;
    clientId: string;
    scopes: string[];
    flow?: 'az-cli' | 'device-code' | 'browser';
}
/**
 * Azure AD auth provider for CLI.
 * Default flow: az-cli (reuses `az login` session — most reliable for Microsoft internal apps).
 * Fallbacks: device-code (headless), browser (interactive).
 */
export declare class AzureAuthProvider {
    private readonly config;
    private credential;
    private cachedToken;
    constructor(config: AuthConfig);
    getToken(): Promise<string>;
    isAuthenticated(): Promise<boolean>;
    login(): Promise<void>;
    logout(): Promise<void>;
    private getCredential;
}
//# sourceMappingURL=azure-auth.d.ts.map