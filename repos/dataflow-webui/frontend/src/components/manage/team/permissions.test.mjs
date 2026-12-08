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


test('review, lineage and export pages follow their individual grants', () => {
    assert.deepEqual(visibleWorkspacePages({ permissions: ['reviews.participate'] }), ['reviews'])
    assert.deepEqual(visibleWorkspacePages({ permissions: ['lineage.view'] }), ['sources'])
    assert.deepEqual(visibleWorkspacePages({ permissions: ['reviews.export'] }), ['exports'])
    assert.deepEqual(visibleWorkspacePages({
        permissions: ['reviews.manage', 'lineage.view', 'datasets.export']
    }), ['reviews', 'sources', 'exports'])
})
