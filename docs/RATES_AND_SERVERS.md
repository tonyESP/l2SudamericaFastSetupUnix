# Matriz de Perfiles Activos: Lineage 2 Sudamérica (Interlude x10)

> [!NOTE]
> Este documento sustituye el estudio histórico multi-crónica (`l2frenzy-interlude`, `l2scarlet-h5`, `valhalla-essence`), cuyos perfiles huérfanos fueron retirados de `config/downloads.json` para mantener paridad 1:1 con [`config/servers.json`](../config/servers.json).

Todos los perfiles activos apuntan a **Lineage 2 Sudamérica (Interlude C6)** con rates **EXP/SP x10, Adena/Drop/Spoil x7**. Para el stack gráfico moderno (`DXVK v3.2.1` + `NTSYNC` + `lsfg-vk`), ver [`MODERN_STACK_GUIDE.md`](MODERN_STACK_GUIDE.md).

| Perfil (`server_id`) | Runner por defecto | Stack gráfico | Política de `update` | Uso recomendado |
|---|---|---|---|---|
| `l2sudamerica-interlude` | `wine-11.22-staging-amd64` | WineD3D clásico | Espejado (`mirror_with_primary: true`) | Fallback seguro / compatibilidad |
| `l2suda-optimizado` | `wine-11.22-staging-amd64` | DXVK `v3.2.1` + `vkBasalt` 32-bit | Primario (`updater.primary: true`) | Juego diario Remaster 60 FPS |
| `l2suda-optimizado-plus` | `wine-11.22-staging-amd64` (WoW64 en `--lsfg`) | DXVK `v3.2.1` (sin `vkBasalt`) | Espejado preservando QoL (`preserve_files`) | Juego diario con mapas/UI QoL y Frame Gen `--lsfg` |
| `l2suda-asedio` | `wine-11.22-staging-amd64` | DXVK `v3.2.1` puro (`vkbasalt: false`) | Espejado (`mirror_with_primary: true`) | Asedios / Mass PvP Ultra-FPS |
| `l2suda-clan-mod` | `wine-11.22-staging-amd64` | DXVK `v3.2.1` puro | Aislado (`mirror_with_primary: false`) | Laboratorio / sandbox independiente |
