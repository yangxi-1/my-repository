import { describe, it, expect } from 'vitest';
import { EXIT_SUCCESS, EXIT_INPUT_ERROR, EXIT_STATE_VIOLATION, EXIT_BACKEND_ERROR, EXIT_AUTH_ERROR, } from '../utils/exit-codes.js';
describe('exit-codes', () => {
    it('U-01: exports correct constants', () => {
        expect(EXIT_SUCCESS).toBe(0);
        expect(EXIT_INPUT_ERROR).toBe(1);
        expect(EXIT_STATE_VIOLATION).toBe(2);
        expect(EXIT_BACKEND_ERROR).toBe(3);
        expect(EXIT_AUTH_ERROR).toBe(4);
    });
});
//# sourceMappingURL=exit-codes.test.js.map