import json
from playwright.async_api import async_playwright
import asyncio
import aiohttp
import copy
import polars as pl


async def run():
    async with async_playwright() as session:
        browser = await session.chromium.launch(headless=False)
        page = await browser.new_page()
        
        await page.set_extra_http_headers(headers={'User-Agent': 'Mozilla/5.0'})
        await page.goto('https://www.quintoandar.com.br/comprar/imovel/maracana-rio-de-janeiro-rj-brasil')
        await page.wait_for_selector('button#cockpit-open-button')
        await page.locator('button#cockpit-open-button').click()
        await page.wait_for_selector('input#salePrice-input-max')
        await page.locator('input#salePrice-input-max').click()
        await page.locator('input#salePrice-input-max').clear()
        await page.locator('input#salePrice-input-max').fill('300000')
        await page.locator('input#salePrice-input-max').press('Tab')
 
        responses = []
        def capture_response(resp):
            if (
                resp.url == 'https://apigw.prod.quintoandar.com.br/house-listing-search/v3/search/list'
                and resp.request.method == 'POST'
            ):
                responses.append(resp)

        page.on('response', capture_response)
        await page.locator('button[data-testid="apply-filters-btn"]').click()
        await page.wait_for_timeout(3000)

        response = responses[-1]
        request = response.request
    
        url = request.url
        cookies = await page.context.cookies()
        headers = await request.all_headers()
        payload = json.loads(request.post_data)

        apartments = await fetch_all_apartments(
            url=url,
            cookies=cookies,
            payload=payload,
            raw_headers=headers,
            referer_url=page.url
        )
        print('Total:', len(apartments))

        excel_file = create_excel_file(apartments)
        print(excel_file)
        
        await browser.close()




def build_request_headers(headers, referer_url):
    return {
        "content-type": headers.get("content-type", "application/json"),
        "accept": headers.get("accept", "application/json"),
        "origin": headers.get("origin", "https://www.quintoandar.com.br"),
        "referer": headers.get("referer", referer_url),
        "user-agent": headers.get("user-agent"),
        "x-ab-test": headers.get("x-ab-test")
    }


async def seed_cookies(session, cookies):
    for cookie in cookies:
        session.cookie_jar.update_cookies(
            {cookie['name']: cookie['value']}
        )


async def fetch_page(session, semaphore, url, payload, headers, offset):
    current_payload = copy.deepcopy(payload)
    current_payload['pagination']['offset'] = offset

    async with semaphore:
        async with session.post(
            url,
            json=current_payload,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=30)
        ) as resp:

            resp.raise_for_status()
            data = await resp.json()
    
    hits = data.get('hits', {}).get('hits', [])
    return hits, data


async def fetch_all_apartments(url, cookies, payload, raw_headers, referer_url):
    requests_headers = build_request_headers(raw_headers, referer_url)
    semaphore = asyncio.Semaphore(10)

    async with aiohttp.ClientSession() as session:
        await seed_cookies(session, cookies)

        first_hits, first_data = await fetch_page(
            session, semaphore, url, payload, requests_headers, 0
        )

        page_size = payload['pagination']['pageSize']
        total = (
            first_data.get('hits', {}).get('total', {}).get('value')
            or first_data.get('hits', {}).get('total')
        )
        if not total:
            all_hits = list(first_hits)
            offset = page_size

            while True:
                hits, _ = await fetch_page(
                    session, semaphore, url, payload, requests_headers, offset
                )
                if not hits:
                    break

                all_hits.extend(item.get('_source', {}) for item in hits)
                if len(hits) < page_size:
                    break

                offset += page_size
            return all_hits
        offsets = list(range(page_size, total, page_size))
        tasks = [
            fetch_page(session, semaphore, url, payload, requests_headers, offset)
            for offset in offsets
        ]

        pages = await asyncio.gather(*tasks)
        all_hits = list(first_hits)

        for hits, _ in pages:
            all_hits.extend(item.get('_source', {}) for item in hits)
        
        return all_hits


def create_excel_file(all_hits):
    df = pl.DataFrame(all_hits)
    return df.write_excel('apartamentos.xlsx')



if __name__ == "__main__":
    asyncio.run(run())

