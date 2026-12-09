import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { App } from './App'

afterEach(() => { cleanup(); vi.unstubAllGlobals(); history.replaceState(null, '', '/') })
const response = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body })

describe('authentication shell', () => {
  it('protects the dashboard when a session is missing', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => response({ detail: 'not authenticated' }, 401)))
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Welcome back' })).toBeTruthy()
    expect(screen.queryByText('Active suppliers')).toBeNull()
  })

  it('shows a real login error and does not expose a dashboard', async () => {
    vi.stubGlobal('fetch', vi.fn(async (path: string) => path.endsWith('/auth/login') ? response({ detail: 'invalid credentials' }, 401) : response({}, 401)))
    render(<App />)
    await screen.findByRole('heading', { name: 'Welcome back' })
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('Organization ID *'), 'demo')
    await user.type(screen.getByLabelText('Email address *'), 'admin@example.test')
    await user.type(screen.getByLabelText('Password *'), 'wrong-password')
    await user.click(screen.getByRole('button', { name: /Sign in/ }))
    expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'invalid credentials')
  })

  it('accepts a session and hides unauthorized navigation and direct routes', async () => {
    history.replaceState(null, '', '/users')
    const current = { id: 'one', organization_id: 'org', email: 'viewer@example.test', display_name: 'Viewer', active: true, roles: ['Viewer'], permissions: ['supplier.read'] }
    vi.stubGlobal('fetch', vi.fn(async (path: string) => path.endsWith('/auth/me') ? response(current) : response({ items: [] })))
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Access restricted' })).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Users' })).toBeNull()
    await waitFor(() => expect(screen.getByRole('link', { name: 'Suppliers' })).toBeTruthy())
  })
})
