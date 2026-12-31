"""分件导入浏览器回归。对本机同源前后端运行，不提交转换任务。

python tests/ui/check_sheet_import.py http://127.0.0.1:8010
"""
import asyncio
import io
import sys
import tempfile
from pathlib import Path

from openpyxl import Workbook
from PIL import Image
from playwright.async_api import async_playwright, expect


def book(name, *rows):
    workbook = Workbook()
    ws = workbook.active
    ws.append(['说明'])
    ws.append(['案卷级档号', '文件级档号', '页号', '题名'])
    ws.append([])
    for code, spec in rows:
        ws.append(['卷01', code, spec, ''])
    data = io.BytesIO()
    workbook.save(data)
    workbook.close()
    return {'name': name + '.xlsx', 'mimeType': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'buffer': data.getvalue()}


async def check(page, base, root):
    source = root / '卷01'
    source.mkdir()
    for n in range(1, 4):
        Image.new('RGB', (64, 64), 'white').save(source / f'{n}.png')
    await page.goto(base)
    path = page.get_by_label('来源目录', exact=True)
    await path.fill(str(root))
    await path.press('Enter')
    upload = page.locator('input[type=file][accept=".xlsx"]').first
    footer = page.locator('[data-slot=page-footer] [role=status]')
    start = page.get_by_role('button', name='开始合并', exact=True)
    spec = page.locator('input[data-r="0"][data-c="2"]')
    await upload.set_input_files(book('初始', ('F1', '１－３')))
    await expect(start).to_be_enabled(timeout=15000)
    await expect(footer).to_contain_text('待实测')
    await upload.set_input_files(book('空表'))
    await expect(page.get_by_text('已保留原分件表', exact=False).first).to_be_visible()
    await expect(spec).to_have_value('１－３')
    await expect(start).to_be_enabled()
    await upload.set_input_files(book('缺页', ('F1', '1-1'), ('F2', '3-3')))
    await expect(footer).to_contain_text('第 2 页没有分件覆盖')
    await expect(footer).to_contain_text('Excel 第 5 行')
    await expect(start).to_be_disabled()
    await page.get_by_title('只显示有问题的件行').click()
    await expect(page.locator('input[data-c="1"]')).to_have_count(1)
    await expect(page.locator('input[data-c="1"]')).to_have_value('F2')
    await page.get_by_role('button', name='核对输出', exact=True).click()
    await expect(page.get_by_role('dialog')).to_contain_text('Excel 第 5 行')
    await page.keyboard.press('Escape')
    await expect(page.get_by_role('dialog')).to_have_count(0)
    await upload.set_input_files(book('同号', ('F1', '1-1'), ('F1', '2-3')))
    await expect(footer).to_contain_text('文件级档号重复')
    await upload.set_input_files(book('正确', ('F1', '1-3')))
    await expect(start).to_be_enabled()
    await spec.fill('1')
    assert await start.is_disabled(), '编辑时旧的校验结果仍允许提交'
    await expect(footer).to_contain_text('单页请填 1-1')
    await expect(footer).not_to_contain_text('实测 0')

    # 先截住真实后端的成功响应，换成行数相同的错误表后才放行。
    waiting, release, returned = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def delay(route):
        response = await route.fetch()
        if route.request.post_data_json['rows'][0]['file_no'] == '慢请求':
            assert (await response.json())['ok']
            waiting.set()
            await release.wait()
            await route.fulfill(response=response)
            returned.set()
        else:
            await route.fulfill(response=response)

    await page.route('**/api/sheet/validate', delay)
    await upload.set_input_files(book('慢表', ('慢请求', '1-3')))
    try:
        await asyncio.wait_for(waiting.wait(), 10)
        await upload.set_input_files(book('新表', ('新件', '2-3')))
        await expect(footer).to_contain_text('第 1 页没有分件覆盖')
    finally:
        release.set()
    await asyncio.wait_for(returned.wait(), 10)
    await page.evaluate('() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
    await expect(start).to_be_disabled()
    await expect(footer).to_contain_text('Excel 第 4 行')
    await expect(footer).to_contain_text('第 1 页没有分件覆盖')
    await spec.fill('1-3')
    await expect(start).to_be_enabled()
    await path.fill(str(root / '其他来源'))
    await expect(start).to_be_disabled()
    await expect(footer).to_contain_text('来源已更换')


async def main(base):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel='msedge' if sys.platform == 'win32' else None)
        try:
            page = await browser.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            with tempfile.TemporaryDirectory() as root:
                await check(page, base, Path(root))
            assert not errors, errors
            print('PASS import, empty, gap, duplicate, pending, stale response, source change')
        finally:
            await browser.close()


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1]))
