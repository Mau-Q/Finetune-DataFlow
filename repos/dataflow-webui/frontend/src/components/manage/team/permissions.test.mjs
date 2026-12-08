import test from 'node:test'
import assert from 'node:assert/strict'
import { canOpenModule, hasModule, visibleWorkspacePages } from './permissions.js'

test('a storage-only project grant gives access to the sidebar and settings', () => {
    const project = { permissions: ['project.storage'] }
    assert.equal(hasModule(project), true)
    assert.equal(canOpenModule('/m/settings', project), true)
    assert.equal(canOpenModule('/m', project), false)
})

test('visualization alone enables both analysis pages without granting the workflow module', () => {
    const project = { permissions: ['visualization.view'] }
    assert.equal(hasModule(project), true)
    assert.equal(canOpenModule('/m/dataviz', project), true)
    assert.equal(canOpenModule('/m/analysis', project), true)
    assert.equal(canOpenModule('/m', project), false)
})


test('lineage access appears under raw datasets and review and export retain separate grants', () => {
    assert.deepEqual(visibleWorkspacePages({ permissions: ['reviews.participate'] }), ['reviews'])
    const lineageOnly = { permissions: ['lineage.view'] }
    assert.ok(canOpenModule('/m/materials', lineageOnly))
    assert.ok(!canOpenModule('/m/training-datasets', lineageOnly))
    assert.deepEqual(visibleWorkspacePages(lineageOnly), [])
    assert.deepEqual(visibleWorkspacePages({ permissions: ['reviews.export'] }), ['exports'])
    assert.deepEqual(visibleWorkspacePages({
        permissions: ['reviews.manage', 'lineage.view', 'datasets.export']
    }), ['reviews', 'exports'])
})
