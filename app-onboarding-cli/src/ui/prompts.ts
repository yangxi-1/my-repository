import { input, select } from '@inquirer/prompts';
import type { AppModel } from '../domain/types.js';

export async function promptAppName(): Promise<string> {
  return input({ message: 'App name:' });
}

export async function promptModel(): Promise<AppModel> {
  return select({
    message: 'Runtime model:',
    choices: [
      { value: 'B2' as const, name: 'B2', description: 'machine-deployed, 11-ring progressive rollout' },
      { value: 'D' as const, name: 'D', description: 'Azure-deployed, single ring' },
    ],
  });
}

export async function promptDescription(): Promise<string> {
  return input({ message: 'Description:' });
}

export async function promptServiceTreeSearch(): Promise<string> {
  return input({ message: 'Search ServiceTree (type to search):' });
}

export async function promptSelectFromList(message: string, choices: Array<{ value: string; name: string }>): Promise<string> {
  return select({ message, choices });
}

export async function promptInput(message: string): Promise<string> {
  return input({ message });
}

export async function promptConfirm(message: string): Promise<boolean> {
  const answer = await select({
    message,
    choices: [
      { value: 'yes', name: 'Yes' },
      { value: 'no', name: 'No' },
    ],
  });
  return answer === 'yes';
}
