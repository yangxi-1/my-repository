import { AzureCliCredential, DeviceCodeCredential, InteractiveBrowserCredential, } from '@azure/identity';
import * as path from 'node:path';
const TOKEN_CACHE_DIR = path.join(process.env.HOME || process.env.USERPROFILE || '~', '.config', 'devx-app');
const TOKEN_CACHE_FILE = 'token-cache.json';
/**
 * Azure AD auth provider for CLI.
 * Default flow: az-cli (reuses `az login` session — most reliable for Microsoft internal apps).
 * Fallbacks: device-code (headless), browser (interactive).
 */
export class AzureAuthProvider {
    config;
    credential = null;
    cachedToken = null;
    constructor(config) {
        this.config = config;
    }
    async getToken() {
        if (this.cachedToken && this.cachedToken.expiresOnTimestamp > Date.now() + 5 * 60 * 1000) {
            return this.cachedToken.token;
        }
        const credential = this.getCredential();
        const token = await credential.getToken(this.config.scopes);
        if (!token) {
            throw new Error('Failed to acquire token — no token returned');
        }
        this.cachedToken = token;
        return token.token;
    }
    async isAuthenticated() {
        try {
            await this.getToken();
            return true;
        }
        catch {
            return false;
        }
    }
    async login() {
        this.credential = null;
        this.cachedToken = null;
        const flow = this.config.flow || 'az-cli';
        if (flow === 'az-cli') {
            console.log('ℹ️  Using Azure CLI auth. Run "az login" if not already logged in.');
        }
        await this.getToken();
    }
    async logout() {
        this.credential = null;
        this.cachedToken = null;
    }
    getCredential() {
        if (this.credential)
            return this.credential;
        const { tenantId, clientId, flow = 'az-cli' } = this.config;
        if (flow === 'az-cli') {
            this.credential = new AzureCliCredential({ tenantId });
        }
        else if (flow === 'browser') {
            this.credential = new InteractiveBrowserCredential({
                tenantId,
                clientId,
                redirectUri: 'http://localhost:44328',
            });
        }
        else {
            this.credential = new DeviceCodeCredential({
                tenantId,
                clientId,
                userPromptCallback: (info) => {
                    console.log('\n🔐 Authentication required:');
                    console.log(`   ${info.message}\n`);
                },
            });
        }
        return this.credential;
    }
}
//# sourceMappingURL=azure-auth.js.map