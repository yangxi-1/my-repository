import * as fs from 'node:fs';
import * as path from 'node:path';
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { FileWorkflowStore } from '../adapters/persistence/file-store.js';
import {
  createWorkflow,
  nextPendingStep,
  canResume,
  rollbackOrder,
  resolveInputs,
  type StepResult,
  type WorkflowState,
  type WorkflowStep,
} from '../domain/workflow.js';
import { WorkflowEngine, type StepExecutor, type WorkflowStore } from '../domain/workflow-engine.js';

class InMemoryWorkflowStore implements WorkflowStore {
  private workflows = new Map<string, WorkflowState>();
  public saves: WorkflowState[] = [];

  async save(state: WorkflowState): Promise<void> {
    const clone = JSON.parse(JSON.stringify(state)) as WorkflowState;
    this.workflows.set(state.id, clone);
    this.saves.push(clone);
  }

  async load(id: string): Promise<WorkflowState | null> {
    return this.workflows.get(id) ?? null;
  }

  async list(): Promise<Array<{ id: string; name: string; status: string; updatedAt: string }>> {
    return [...this.workflows.values()].map((workflow) => ({
      id: workflow.id,
      name: workflow.name,
      status: workflow.status,
      updatedAt: workflow.updatedAt,
    }));
  }

  async delete(id: string): Promise<void> {
    this.workflows.delete(id);
  }
}

const steps: WorkflowStep[] = [
  {
    id: 'register',
    name: 'Register app',
    description: 'Create the app registration',
    rollbackable: true,
  },
  {
    id: 'configure',
    name: 'Configure app',
    description: 'Apply configuration',
    rollbackable: true,
    inputs: {
      appId: '{{steps.register.output.id}}',
      welcome: 'hello-{{steps.register.output.slug}}',
    },
  },
  {
    id: 'publish',
    name: 'Publish app',
    description: 'Publish the app',
    rollbackable: true,
    inputs: {
      environment: '{{steps.configure.output.environment}}',
    },
  },
];

function markCompleted(state: WorkflowState, stepId: string, output: Record<string, unknown> = {}): void {
  const result = state.results.find((entry) => entry.stepId === stepId);
  if (!result) {
    return;
  }

  result.status = 'completed';
  result.output = output;
  result.completedAt = new Date().toISOString();
}

describe('workflow helpers', () => {
  it('createWorkflow() creates state with correct initial values', () => {
    const workflow = createWorkflow('wf-1', 'Onboard app', steps);

    expect(workflow.id).toBe('wf-1');
    expect(workflow.name).toBe('Onboard app');
    expect(workflow.status).toBe('pending');
    expect(workflow.steps).toEqual(steps);
    expect(workflow.results).toHaveLength(steps.length);
    expect(workflow.results.every((result) => result.status === 'pending')).toBe(true);
    expect(workflow.createdAt).toBe(workflow.updatedAt);
  });

  it('nextPendingStep() returns first pending step and null when all done', () => {
    const workflow = createWorkflow('wf-1', 'Onboard app', steps);
    expect(nextPendingStep(workflow)?.id).toBe('register');

    markCompleted(workflow, 'register', { id: 'app-1' });
    expect(nextPendingStep(workflow)?.id).toBe('configure');

    markCompleted(workflow, 'configure', { environment: 'prod' });
    markCompleted(workflow, 'publish', { published: true });
    expect(nextPendingStep(workflow)).toBeNull();
  });

  it('canResume() is true when partially completed and false when fresh or done', () => {
    const fresh = createWorkflow('wf-1', 'Onboard app', steps);
    expect(canResume(fresh)).toBe(false);

    markCompleted(fresh, 'register', { id: 'app-1' });
    fresh.status = 'running';
    expect(canResume(fresh)).toBe(true);

    fresh.status = 'completed';
    expect(canResume(fresh)).toBe(false);
  });

  it('rollbackOrder() returns completed steps in reverse order', () => {
    const workflow = createWorkflow('wf-1', 'Onboard app', steps);
    markCompleted(workflow, 'register', { id: 'app-1' });
    markCompleted(workflow, 'configure', { environment: 'prod' });

    expect(rollbackOrder(workflow).map((result) => result.stepId)).toEqual(['configure', 'register']);
  });

  it('resolveInputs() resolves step output templates correctly', () => {
    const results: StepResult[] = [
      {
        stepId: 'register',
        status: 'completed',
        output: { id: 'app-123', slug: 'my-app', details: { owner: 'team-a' } },
        startedAt: '2024-01-01T00:00:00.000Z',
        completedAt: '2024-01-01T00:00:01.000Z',
      },
    ];

    expect(resolveInputs({
      appId: '{{steps.register.output.id}}',
      owner: '{{steps.register.output.details.owner}}',
      label: 'app-{{steps.register.output.slug}}',
    }, results)).toEqual({
      appId: 'app-123',
      owner: 'team-a',
      label: 'app-my-app',
    });
  });
});

describe('WorkflowEngine', () => {
  let store: InMemoryWorkflowStore;

  beforeEach(() => {
    store = new InMemoryWorkflowStore();
  });

  it('run() executes steps in order and persists after each transition', async () => {
    const executionOrder: string[] = [];
    const registerExecute = vi.fn(async () => {
      executionOrder.push('register');
      return { id: 'app-123', slug: 'demo' };
    });
    const configureExecute = vi.fn(async (_step: WorkflowStep, inputs: Record<string, unknown>) => {
      executionOrder.push('configure');
      expect(inputs).toEqual({ appId: 'app-123', welcome: 'hello-demo' });
      return { environment: 'prod' };
    });
    const publishExecute = vi.fn(async (_step: WorkflowStep, inputs: Record<string, unknown>) => {
      executionOrder.push('publish');
      expect(inputs).toEqual({ environment: 'prod' });
      return { published: true };
    });

    const engine = new WorkflowEngine({
      executors: new Map<string, StepExecutor>([
        ['register', { execute: registerExecute }],
        ['configure', { execute: configureExecute }],
        ['publish', { execute: publishExecute }],
      ]),
      store,
    });

    const result = await engine.run(createWorkflow('wf-1', 'Onboard app', steps));

    expect(executionOrder).toEqual(['register', 'configure', 'publish']);
    expect(result.status).toBe('completed');
    expect(result.results.map((entry) => entry.status)).toEqual(['completed', 'completed', 'completed']);
    expect(store.saves).toHaveLength(7);
    expect(store.saves.at(-1)?.status).toBe('completed');
  });

  it('run() stops on failure and marks the workflow failed', async () => {
    const configureError = new Error('configuration failed');
    const engine = new WorkflowEngine({
      executors: new Map<string, StepExecutor>([
        ['register', { execute: vi.fn(async () => ({ id: 'app-123', slug: 'demo' })) }],
        ['configure', { execute: vi.fn(async () => { throw configureError; }) }],
        ['publish', { execute: vi.fn(async () => ({ published: true })) }],
      ]),
      store,
    });

    const result = await engine.run(createWorkflow('wf-1', 'Onboard app', steps));

    expect(result.status).toBe('failed');
    expect(result.results.find((entry) => entry.stepId === 'register')?.status).toBe('completed');
    expect(result.results.find((entry) => entry.stepId === 'configure')?.status).toBe('failed');
    expect(result.results.find((entry) => entry.stepId === 'configure')?.error).toBe('configuration failed');
    expect(result.results.find((entry) => entry.stepId === 'publish')?.status).toBe('pending');
  });

  it('run() resumes from the last completed step', async () => {
    const workflow = createWorkflow('wf-1', 'Onboard app', steps);
    markCompleted(workflow, 'register', { id: 'app-123', slug: 'demo' });
    workflow.status = 'running';

    const registerExecute = vi.fn(async () => ({ id: 'app-123', slug: 'demo' }));
    const configureExecute = vi.fn(async () => ({ environment: 'prod' }));
    const publishExecute = vi.fn(async () => ({ published: true }));

    const engine = new WorkflowEngine({
      executors: new Map<string, StepExecutor>([
        ['register', { execute: registerExecute }],
        ['configure', { execute: configureExecute }],
        ['publish', { execute: publishExecute }],
      ]),
      store,
    });

    const result = await engine.run(workflow);

    expect(registerExecute).not.toHaveBeenCalled();
    expect(configureExecute).toHaveBeenCalledOnce();
    expect(publishExecute).toHaveBeenCalledOnce();
    expect(result.status).toBe('completed');
  });

  it('rollback() calls rollback on completed steps in reverse order', async () => {
    const workflow = createWorkflow('wf-1', 'Onboard app', steps);
    markCompleted(workflow, 'register', { id: 'app-123' });
    markCompleted(workflow, 'configure', { environment: 'prod' });
    workflow.status = 'failed';

    const rollbackCalls: string[] = [];
    const engine = new WorkflowEngine({
      executors: new Map<string, StepExecutor>([
        ['register', {
          execute: vi.fn(async () => ({ id: 'app-123' })),
          rollback: vi.fn(async () => {
            rollbackCalls.push('register');
          }),
        }],
        ['configure', {
          execute: vi.fn(async () => ({ environment: 'prod' })),
          rollback: vi.fn(async () => {
            rollbackCalls.push('configure');
          }),
        }],
        ['publish', { execute: vi.fn(async () => ({ published: true })) }],
      ]),
      store,
    });

    const result = await engine.rollback(workflow);

    expect(rollbackCalls).toEqual(['configure', 'register']);
    expect(result.status).toBe('rolled-back');
    expect(result.results.find((entry) => entry.stepId === 'register')?.status).toBe('pending');
    expect(result.results.find((entry) => entry.stepId === 'configure')?.status).toBe('pending');
  });
});

describe('FileWorkflowStore', () => {
  let tempDir: string;

  beforeEach(() => {
    tempDir = path.join(process.cwd(), `.workflow-store-test-${Date.now()}-${Math.random().toString(16).slice(2)}`);
    fs.mkdirSync(tempDir, { recursive: true });
  });

  afterEach(() => {
    fs.rmSync(tempDir, { recursive: true, force: true });
  });

  it('save/load/list/delete performs a round-trip', async () => {
    const store = new FileWorkflowStore(tempDir);
    const first = createWorkflow('wf-1', 'First workflow', steps);
    const second = createWorkflow('wf-2', 'Second workflow', steps);
    second.status = 'running';
    second.updatedAt = new Date(Date.now() + 1000).toISOString();

    await store.save(first);
    await store.save(second);

    const loaded = await store.load('wf-1');
    expect(loaded).toEqual(first);

    const listed = await store.list();
    expect(listed).toHaveLength(2);
    expect(listed.map((entry) => entry.id)).toEqual(['wf-2', 'wf-1']);

    await store.delete('wf-1');
    expect(await store.load('wf-1')).toBeNull();
  });
});
