import { expect, test } from '@playwright/test';

test('workspace deletion requires confirmation and persists after reload', async ({ page }) => {
  const user = `delete-${crypto.randomUUID().slice(0, 8)}`;
  await page.goto('/');
  await page.getByRole('button', { name: 'Create an account' }).click();
  await page.getByRole('textbox', { name: 'Username' }).fill(user);
  await page.getByRole('textbox', { name: 'Email' }).fill(`${user}@example.test`);
  await page.getByLabel('Password').fill('fixture-password-for-test');
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.getByRole('textbox', { name: 'Desired solution' }).fill('Disposable deletion assessment');
  await page.getByRole('button', { name: 'Create workspace' }).click();
  await page.getByRole('button', { name: 'Hub', exact: true }).click();

  const remove = page.getByRole('button', { name: 'Delete Disposable deletion assessment' });
  await remove.click();
  const dialog = page.getByRole('dialog', { name: 'Delete workspace?' });
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(remove).toBeVisible();
  await remove.click();
  await dialog.getByRole('button', { name: 'Delete workspace' }).click();
  await expect(dialog).toBeHidden();
  await page.reload();
  await expect(page.getByRole('heading', { name: 'New assessment' })).toBeVisible();
  await expect(remove).toHaveCount(0);
});
