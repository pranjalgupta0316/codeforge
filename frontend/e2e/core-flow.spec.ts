import { expect, test } from '@playwright/test'

test('register, create a project and a task with acceptance criteria, then sign out and back in', async ({ page }, info) => {
  const email = `e2e-${info.project.name}-${Date.now()}@example.com`
  const password = 'e2e-password-123456'

  await page.goto('/')
  await page.getByRole('link', { name: 'Get started' }).first().click()
  await page.getByLabel('Name').fill('E2E User')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('heading', { name: /Welcome, E2E User/ })).toBeVisible()

  await page.goto('/app/tasks')
  await page.getByRole('button', { name: /Create a project|New project/ }).first().click()
  await page.getByLabel('Name').fill('Checkout revamp')
  await page.getByRole('button', { name: 'Create project' }).click()

  await page.getByRole('button', { name: 'New task' }).first().click()
  await page.getByLabel('Title').fill('Validate card expiry')
  await page.getByLabel('Acceptance criteria').fill('Expired cards are rejected\nError message is shown')
  await page.getByRole('button', { name: 'Create task' }).click()
  await page.getByText('Validate card expiry').first().click()
  await expect(page.getByText('Acceptance criteria (0/2 met)')).toBeVisible()

  // Session survives reload (HttpOnly cookie), and protected pages redirect after sign-out.
  await page.reload()
  await expect(page.getByText('Validate card expiry').first()).toBeVisible()
  await page.goto('/app')
  const signOut = page.getByRole('button', { name: 'Sign out' })
  await signOut.click()
  await page.goto('/app/tasks')
  await expect(page).toHaveURL(/\/login\?next=/)

  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app\/tasks/)
})
