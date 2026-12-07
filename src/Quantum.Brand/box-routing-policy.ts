export const boxAutomaticRoute = 'quantum-box-auto'
export const boxServers = ['server1', 'server2', 'server3'] as const
export type BoxServer = typeof boxServers[number]

export function boxServerOf(model: string): BoxServer | undefined {
  return boxServers.find(server => model.startsWith(`${server}::`) && model.length > server.length + 2)
}

export function orderedBoxModels(ids: readonly string[]): string[] {
  const stable = [...ids].sort()
  return boxServers.flatMap(server => {
    const model = stable.find(id => boxServerOf(id) === server)
    return model === undefined ? [] : [model]
  })
}
