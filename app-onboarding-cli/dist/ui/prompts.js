import { input, select } from '@inquirer/prompts';
export async function promptAppName() {
    return input({ message: 'App name:' });
}
export async function promptModel() {
    return select({
        message: 'Runtime model:',
        choices: [
            { value: 'B2', name: 'B2', description: 'machine-deployed, 11-ring progressive rollout' },
            { value: 'D', name: 'D', description: 'Azure-deployed, single ring' },
        ],
    });
}
export async function promptDescription() {
    return input({ message: 'Description:' });
}
export async function promptServiceTreeSearch() {
    return input({ message: 'Search ServiceTree (type to search):' });
}
export async function promptSelectFromList(message, choices) {
    return select({ message, choices });
}
export async function promptInput(message) {
    return input({ message });
}
export async function promptConfirm(message) {
    const answer = await select({
        message,
        choices: [
            { value: 'yes', name: 'Yes' },
            { value: 'no', name: 'No' },
        ],
    });
    return answer === 'yes';
}
//# sourceMappingURL=prompts.js.map