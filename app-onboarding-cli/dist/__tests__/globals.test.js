import { describe, it, expect } from 'vitest';
import { Command } from 'commander';
import { addGlobalOptions, getGlobalOptions, isInteractive } from '../utils/globals.js';
describe('globals', () => {
    it('U-02: addGlobalOptions adds --format, --non-interactive, --verbose', () => {
        const cmd = new Command('test');
        addGlobalOptions(cmd);
        const optNames = cmd.options.map(o => o.long);
        expect(optNames).toContain('--format');
        expect(optNames).toContain('--non-interactive');
        expect(optNames).toContain('--verbose');
    });
    it('U-03: getGlobalOptions reads globals correctly', () => {
        const program = new Command();
        program.option('--format <format>', '', 'text');
        program.option('--non-interactive', '', false);
        program.option('--verbose', '', false);
        program.parse(['node', 'test', '--format', 'json', '--verbose'], { from: 'user' });
        const opts = getGlobalOptions(program);
        expect(opts.format).toBe('json');
        expect(opts.verbose).toBe(true);
        expect(opts.nonInteractive).toBe(false);
    });
    it('U-04: isInteractive returns true when nonInteractive is false', () => {
        expect(isInteractive({ format: 'text', nonInteractive: false, verbose: false })).toBe(true);
    });
    it('U-05: isInteractive returns false when nonInteractive is true', () => {
        expect(isInteractive({ format: 'text', nonInteractive: true, verbose: false })).toBe(false);
    });
});
//# sourceMappingURL=globals.test.js.map