import { expect, test } from '@playwright/test';

test('keyboard intake, evidence review, and independent scenario fork', async ({ page }) => {
  const user = `review-${crypto.randomUUID().slice(0, 8)}`;
  await page.goto('/');
  await page.getByRole('button', { name: 'Create an account' }).click();
  await page.getByRole('textbox', { name: 'Username' }).fill(user);
  await page.getByRole('textbox', { name: 'Email' }).fill(`${user}@example.test`);
  await page.getByLabel('Password').fill('fixture-password-for-test');
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.getByRole('textbox', { name: 'Desired solution' }).fill(
    'Assess internal service desk evidence with RAG.\nExpected active users: 120',
  );
  await page.getByRole('button', { name: 'Create workspace' }).press('Enter');
  await expect(page.getByRole('heading', { name: '1. Solution Intake & Evidence' })).toBeVisible();
  await page.getByLabel('Select evidence files').setInputFiles({
    name: 'tickets.csv', mimeType: 'text/csv', buffer: Buffer.from('month,count\nJune,7\n'),
  });
  await expect(page.getByText('Completed', { exact: true })).toBeVisible({ timeout: 25_000 });
  await page.getByRole('button', { name: 'Save and proceed to evidence review' }).press('Enter');
  await expect(page.getByRole('heading', { name: '2. Evidence Review & Citation Inspector' })).toBeVisible();
  const search = page.getByRole('textbox', { name: 'Search source excerpts' });
  await search.fill('June');
  await expect(page.getByText('June | 7', { exact: true }).first()).toBeVisible();
  await page.getByRole('button', { name: 'Confirm provenance' }).press('Enter');
  await expect(page.getByRole('button', { name: 'Confirm provenance' })).toBeDisabled();
  await page.getByRole('button', { name: 'Fork scenario' }).click();
  await expect(page.getByLabel('Scenario version')).toContainText('v1.1');
  await expect(page.getByText('June | 7', { exact: true }).first()).toBeVisible();
  await page.getByRole('button', { name: 'Override value' }).press('Enter');
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('textbox', { name: 'Reviewed value' }).fill('June, 8');
  await dialog.getByRole('textbox', { name: 'Rationale' }).fill('Reconciled with the ticket owner');
  await dialog.getByRole('button', { name: 'Save override' }).press('Enter');
  await expect(dialog).toBeHidden();
  await expect(page.getByText('June, 8', { exact: true }).first()).toBeVisible();
  await page.getByLabel('Scenario version').selectOption({ label: 'v1.0' });
  await expect(page.getByText('June | 7', { exact: true }).first()).toBeVisible();
  await expect(page.getByText('June, 8', { exact: true })).toHaveCount(0);

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole('heading', { name: 'Citation & snippet' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole('button', { name: '1. Solution Intake & Evidence' }).press('Enter');
  await expect(page.getByRole('heading', { name: '1. Solution Intake & Evidence' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

  await page.getByRole('button', { name: '3. Workload & Demand' }).press('Enter');
  await page.getByRole('button', { name: 'Propose from evidence' }).press('Enter');
  await page.getByRole('radio', { name: /120 users/ }).check();
  await page.getByRole('button', { name: 'Apply selected values (1)' }).press('Enter');
  await expect(page.getByRole('spinbutton', { name: 'Active users', exact: true })).toHaveValue('120');
  await page.getByRole('button', { name: 'Calculate and save scenario' }).press('Enter');
  await expect(page.getByText('Saved workload citations (1)')).toBeVisible();

  await page.getByRole('button', { name: '6. Pipeline & Infra Sizing' }).press('Enter');
  await page.getByRole('spinbutton', { name: 'Input USD per million tokens' }).fill('2');
  await page.getByRole('spinbutton', { name: 'Output USD per million tokens' }).fill('4');
  await page.getByRole('button', { name: 'Calculate and save scenario' }).press('Enter');
  await expect(page.getByRole('heading', { name: 'Sizing and bill of materials' })).toBeVisible();
  await page.getByRole('button', { name: 'Isometric topology' }).press('Enter');
  await expect(page.getByRole('button', { name: 'Isometric topology' })).toHaveAttribute('aria-pressed', 'true');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole('button', { name: '8. Lifecycle TCO & Approval' }).press('Enter');
  await expect(page.getByRole('heading', { name: '8. Lifecycle TCO & Approval' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve for production' })).toBeDisabled();
  const download = page.waitForEvent('download');
  await page.getByRole('link', { name: 'Export proposal (.md)' }).press('Enter');
  expect((await download).suggestedFilename()).toBe('assessment.md');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
