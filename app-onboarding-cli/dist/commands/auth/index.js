export function registerLoginCommand(program, auth) {
    program
        .command('login')
        .description('Authenticate with Azure AD (device-code or browser flow)')
        .action(async () => {
        if (!auth) {
            console.error('❌ Auth not configured. Set AZURE_TENANT_ID, AZURE_CLIENT_ID, and API_SCOPE environment variables.');
            process.exitCode = 1;
            return;
        }
        try {
            console.log('🔐 Starting authentication...');
            await auth.login();
            console.log('✅ Authenticated successfully. Token cached to ~/.config/devx-app/');
        }
        catch (err) {
            console.error(`❌ Login failed: ${err.message || err}`);
            process.exitCode = 1;
        }
    });
    program
        .command('logout')
        .description('Clear cached authentication tokens')
        .action(async () => {
        if (!auth) {
            console.log('ℹ️  No auth configured.');
            return;
        }
        await auth.logout();
        console.log('✅ Logged out. Cached tokens removed.');
    });
    program
        .command('whoami')
        .description('Check current authentication status')
        .action(async () => {
        if (!auth) {
            console.log('ℹ️  Auth not configured (running in mock mode?)');
            return;
        }
        const ok = await auth.isAuthenticated();
        if (ok) {
            console.log('✅ Authenticated');
        }
        else {
            console.log('❌ Not authenticated. Run: devx app login');
        }
    });
}
//# sourceMappingURL=index.js.map