import { createElement, useEffect, useState } from 'react'
import type { WorkspaceSummary } from '../types'

const loadedModules = new Map<string, Promise<unknown>>()

function loadModule(url: string) {
  let pending = loadedModules.get(url)
  if (!pending) {
    pending = import(/* @vite-ignore */ url)
    loadedModules.set(url, pending)
  }
  return pending
}

export function PluginWorkspace({ workspace, runId }: { workspace: WorkspaceSummary; runId: string }) {
  const [ready, setReady] = useState(customElements.get(workspace.element_name) !== undefined)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    loadModule(workspace.module_url)
      .then(() => { if (active) setReady(true) })
      .catch(reason => { if (active) setError(reason instanceof Error ? reason.message : String(reason)) })
    return () => { active = false }
  }, [workspace.module_url])

  if (error) return <div className="plugin-state error-copy">Workspace failed to load: {error}</div>
  if (!ready) return <div className="plugin-state">Loading {workspace.label}</div>
  return <div className="mode-enter plugin-host">{createElement(workspace.element_name, { 'run-id': runId })}</div>
}
