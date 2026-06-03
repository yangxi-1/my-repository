import * as fs from 'node:fs';
import * as path from 'node:path';
import type { WorkflowStore } from '../../domain/workflow-engine.js';
import type { WorkflowState } from '../../domain/workflow.js';

const STORE_DIR = '.devx/workflows';

function workflowPath(dir: string, id: string): string {
  return path.join(dir, `${id}.json`);
}

export class FileWorkflowStore implements WorkflowStore {
  private dir: string;

  constructor(baseDir?: string) {
    this.dir = path.join(baseDir || process.cwd(), STORE_DIR);
  }

  async save(state: WorkflowState): Promise<void> {
    await fs.promises.mkdir(this.dir, { recursive: true });
    await fs.promises.writeFile(
      workflowPath(this.dir, state.id),
      JSON.stringify(state, null, 2),
      'utf-8',
    );
  }

  async load(id: string): Promise<WorkflowState | null> {
    try {
      const content = await fs.promises.readFile(workflowPath(this.dir, id), 'utf-8');
      return JSON.parse(content) as WorkflowState;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
        return null;
      }

      throw error;
    }
  }

  async list(): Promise<Array<{ id: string; name: string; status: string; updatedAt: string }>> {
    try {
      const entries = await fs.promises.readdir(this.dir, { withFileTypes: true });
      const workflows = await Promise.all(
        entries
          .filter((entry) => entry.isFile() && entry.name.endsWith('.json'))
          .map(async (entry) => {
            const content = await fs.promises.readFile(path.join(this.dir, entry.name), 'utf-8');
            const workflow = JSON.parse(content) as WorkflowState;
            return {
              id: workflow.id,
              name: workflow.name,
              status: workflow.status,
              updatedAt: workflow.updatedAt,
            };
          }),
      );

      return workflows.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt));
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
        return [];
      }

      throw error;
    }
  }

  async delete(id: string): Promise<void> {
    try {
      await fs.promises.unlink(workflowPath(this.dir, id));
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') {
        throw error;
      }
    }
  }
}
