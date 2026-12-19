// Runs only against the loopback server and disposable profile created by check_release.py.
const assert = require('node:assert/strict')
const {chromium} = require('playwright-core')

async function verify() {
  const [, , port, pdf, png] = process.argv
  assert.match(port, /^\d{4,5}$/)
  const origin = 'http://127.0.0.1:' + port
  const key = process.platform === 'darwin' ? 'Meta' : 'Control'
  const browser = await chromium.launch(process.arch === 'arm64' && process.platform === 'linux'
    ? {headless:true} : {headless:true, channel:'chrome'})
  try {
    console.log('Browser version:', browser.version())
    const page = await browser.newPage({viewport:{width:1440, height:960}})
    const errors = []
    page.setDefaultTimeout(12000)
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin === origin) return route.continue()
      errors.push('Unexpected external browser request')
      return route.abort()
    })
    await page.goto(origin)
    await page.click('#shelf button.card')
    await page.click('#edit')
    assert.equal(await page.inputValue('#title'), '読書テスト')
    await page.fill('#title', '銀河の図書館 改訂版')
    await page.setInputFiles('#files', [pdf, png])
    await page.click('#bookForm button[type=submit]')
    await page.click('#manual')
    await page.fill('#modal textarea', '銀河の色は？')
    await page.click('#actions .primary')
    await page.locator('#cards .open', {hasText:'銀河の色は？'}).click()
    const writing = page.locator('#writing')
    const output = '銀河の読書会で、銀河の図を読む。'
    await writing.fill(output)
    const saved = page.waitForResponse(origin + '/api/save')
    await writing.press(key + '+s')
    assert.equal((await saved).status(), 200)
    await writing.press(key + '+f')
    await page.fill('#findText', '銀河')
    assert.equal(await page.textContent('#findCount'), '1 / 2')
    await page.click('#findNext')
    assert.equal(await page.textContent('#findCount'), '2 / 2')
    await page.reload()
    await page.click('#shelf button.card')
    await page.locator('#cards .open', {hasText:'銀河の色は？'}).click()
    assert.equal(await writing.inputValue(), output)
    assert.deepEqual(errors, [])
  } finally {
    await browser.close()
  }
}

verify().catch(error => {
  console.error(error)
  process.exitCode = 1
})
