import math
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
import polars as pl

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
from time import sleep

from unidecode import unidecode

URL = "https://www.zapimoveis.com.br/"
headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Upgrade-Insecure-Requests": "1",
    "Referer": "https://www.google.com/",
}

neighborhood_street = input('Digite o bairro / rua desejado: ')
city = input('Digite a cidade / sigla do estado desejado (Exemplo: rio de janeiro ou rj): ')


tipo_imovel = input('''Tipo de imóvel:
[1] Apartamento
[2] Casa
[3] Casa de condomínio  
[4] Kitnet/Studio
[5] Todos
''')

comprar_alugar = input('Comprar ou alugar o imóvel (comprar/alugar): ') #venda ou aluguel
valor = int(''.join(filter(str.isdigit, input('Qual o valor máximo para comprar o imóvel: '))))


url = URL + '/venda' + '?tipos=apartamento_residencial' + f'&precoMaximo={valor}'


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(user_agent=headers['User-Agent'])
    page = context.new_page()
    page.goto(url)
    page.wait_for_selector('input')
    input_btn = page.locator('input[data-cy="autocomplete-input"]')
    input_btn.click()
    input_btn.fill(neighborhood_street + ' ' + city); 
    sleep(2)
    url_antiga = page.evaluate("() => window.location.href")
    page.locator('button[data-cy="autocomplete-item"]').first.click()
    page.wait_for_function("(url) => window.location.href !== url", arg=url_antiga)
    url_nova = page.evaluate("() => window.location.href")
    print(url_nova)
    browser.close()

    


def validar_resposta(response):
    response.raise_for_status()
    if "Attention Required! | Cloudflare" in response.text:
        raise RuntimeError("Requisicao bloqueada pelo Cloudflare")


def montar_url(pagina):
    return f"{url_nova}&pagina={pagina}"


def extrair_qtd_apartamentos():
    with requests.Session() as session:
        response = session.get(montar_url(1), headers=headers, timeout=30)
        validar_resposta(response)
        soup = BeautifulSoup(response.text, "html.parser")
        h1 = soup.find("h1")
        if h1 is None:
            raise RuntimeError("Nao foi possivel localizar o total de imoveis na pagina inicial")

        match = re.search(r"(\d[\d\.]*)", h1.get_text(" ", strip=True))
        if match is None:
            raise RuntimeError("Nao foi possivel extrair o total de imoveis da pagina inicial")

        return int(match.group(1).replace(".", ""))


def buscar_pagina(pagina):
    listings = []
    with requests.Session() as session:
        response = session.get(montar_url(pagina), headers=headers, timeout=30)
        validar_resposta(response)
        soup = BeautifulSoup(response.text, "html.parser")
        containers = soup.find_all("li", attrs={"data-cy": "rp-property-cd"})

        for container in containers:
            try:
                condominium_container = container.find('a').find('p', class_='typo-caption').text.split('•')
                cond_price = condominium_container[0].replace('Cond. ', '').replace('R$ ', '').strip()
                iptu = condominium_container[1].replace('IPTU ', '').replace('R$ ', '').strip()
            
            except Exception as e:
                print(e)
                continue

            # Bairro e Cidade
            neighborhood_city = ''.join(text.strip() for text in container.find('a').find('h2').find_all(string=True, recursive=False)).strip().split(',')
            

            # Lista de comodidades
            m2 = container.find('a').find_all('li', attrs={'data-cy': 'rp-cardProperty-propertyArea-txt'})[0].find_all('h3')[0].text.replace('Tamanho do imóvel ', '').replace(' m²', '').strip().split(' - ')[-1]
            bedrooms = container.find('a').find_all('li', attrs={'data-cy': 'rp-cardProperty-bedroomQuantity-txt'})[0].find_all('h3')[0].text.replace('Quantidade de quartos ', '').strip().split(' - ')[-1]
            bathrooms = container.find('a').find_all('li', attrs={'data-cy': 'rp-cardProperty-bathroomQuantity-txt'})[0].find_all('h3')[0].text.replace('Quantidade de banheiros ', '').strip().split(' - ')[-1]
            garages_tag = container.find('a').find('li', attrs={'data-cy': 'rp-cardProperty-parkingSpacesQuantity-txt'})
            garages = 0
            if garages_tag and garages_tag.find('h3'):
                garages = garages_tag.find('h3').text.replace('Quantidade de vagas de garagem ', '').strip().split(' - ')[-1]

            listings.append({
                'link': container.find('a').get('href'),
                'title': container.find('a').get('title'),
                'neighborhood': neighborhood_city[0],
                'city': neighborhood_city[1],
                'street': container.find('a').find('p', attrs={'data-cy': 'rp-cardProperty-street-txt'}).text,
                'price': container.find('span', class_='typo-title-small').text.replace('R$ ', '').strip(),
                'condominium': cond_price,
                'iptu': iptu,
                'apart_size': int(m2),
                'bedrooms': int(bedrooms),
                'bathrooms': int(bathrooms),
                'garages': int(garages)
            })
        
        return listings


def create_excel(list) -> pl.DataFrame:
    df = pl.DataFrame(list)
    df.write_excel('imoveis.xlsx')
    busca = unidecode(neighborhood_street.lower())

    df_filtrado = df.filter(
        pl.col("neighborhood")
        .map_elements(lambda x: unidecode(x.lower()) if x else x, return_dtype=pl.String)
        .str.contains(busca, literal=True)
    )
    print(df_filtrado)

listings_final = []
def run():
    qtd_apartamentos = extrair_qtd_apartamentos()
    max_requests = math.ceil(qtd_apartamentos / 30)
    resultados = [None] * max_requests

    with ThreadPoolExecutor(max_workers=20) as executor:
        tarefas = {
            executor.submit(buscar_pagina, pagina): pagina
            for pagina in range(1, max_requests + 1)
        }

        for future in as_completed(tarefas):
            pagina = tarefas[future]
            resultados[pagina - 1] = future.result()

    for resultado in resultados:    
        listings_final.extend(resultado)
    
    create_excel(listings_final)


run()
