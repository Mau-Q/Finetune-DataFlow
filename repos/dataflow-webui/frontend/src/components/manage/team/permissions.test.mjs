import test from 'node:test'
import assert from 'node:assert/strict'
import { canOpenModule, hasModule } from './permissions.js'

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
