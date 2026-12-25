"""Base canonica de bairros de Porto Alegre e suas regioes.

Fonte: 94 bairros oficiais (Lei Municipal 12.112/2016) agrupados pelas
Regioes de Gestao do Planejamento e Orcamento Participativo (RGP-1..RGP-8),
conforme lista publica de bairros por regiao da Prefeitura/Wikipedia.
Bairros nao citados no agrupamento RGP foram alocados pela posicao geografica.
"""
import unicodedata

# regiao (rotulo de exibicao) -> [bairro (nome de exibicao)]
REGIOES = {
    "Centro (RGP-1)": [
        "Auxiliadora", "Azenha", "Bela Vista", "Bom Fim", "Centro Histórico",
        "Cidade Baixa", "Farroupilha", "Floresta", "Independência",
        "Jardim Botânico", "Menino Deus", "Moinhos de Vento", "Mont'Serrat",
        "Petrópolis", "Praia de Belas", "Rio Branco", "Santa Cecília", "Santana",
    ],
    "Humaitá / Navegantes (RGP-2)": [
        "Anchieta", "Farrapos", "Humaitá", "Navegantes", "São Geraldo",
    ],
    "Noroeste (RGP-2)": [
        "Boa Vista", "Cristo Redentor", "Higienópolis", "Jardim Europa",
        "Jardim Floresta", "Jardim Lindóia", "Jardim São Pedro", "Passo d'Areia",
        "Santa Maria Goretti", "São João", "Vila Ipiranga",
    ],
    "Ilhas (RGP-2)": ["Arquipélago"],
    "Norte (RGP-3)": [
        "Parque Santa Fé", "Santa Rosa de Lima", "Sarandi",
    ],
    "Eixo Baltazar (RGP-3)": [
        "Costa e Silva", "Jardim Itu", "Jardim Leopoldina", "Jardim Sabará",
        "Passo das Pedras", "Rubem Berta",
    ],
    "Leste (RGP-4)": [
        "Bom Jesus", "Chácara das Pedras", "Jardim Carvalho", "Jardim do Salso",
        "Morro Santana", "Três Figueiras", "Vila Jardim",
    ],
    "Nordeste (RGP-4)": ["Mário Quintana"],
    "Glória (RGP-5)": ["Belém Velho", "Cascata", "Glória"],
    "Cruzeiro (RGP-5)": ["Medianeira", "Santa Tereza"],
    "Cristal (RGP-5)": ["Cristal"],
    "Centro-Sul (RGP-6)": [
        "Camaquã", "Campo Novo", "Cavalhada", "Nonoai", "Teresópolis", "Vila Nova",
    ],
    "Zona Sul (RGP-6)": [
        "Aberta dos Morros", "Boa Vista do Sul", "Espírito Santo", "Guarujá",
        "Hípica", "Ipanema", "Jardim Isabel", "Pedra Redonda", "Serraria",
        "Sétimo Céu", "Tristeza", "Vila Assunção", "Vila Conceição",
    ],
    "Lomba do Pinheiro (RGP-7)": ["Agronomia", "Lomba do Pinheiro"],
    "Partenon (RGP-7)": [
        "Coronel Aparício Borges", "Partenon", "Santo Antônio",
        "Vila João Pessoa", "Vila São José",
    ],
    "Restinga (RGP-8)": ["Pitinga", "Restinga"],
    "Extremo-Sul (RGP-8)": [
        "Belém Novo", "Chapéu do Sol", "Extrema", "Lageado", "Lami",
        "Ponta Grossa", "São Caetano",
    ],
}

# O bairro oficial "Sao Sebastiao" aparece nos portais como Parque Sao Sebastiao.
# Incluido na regiao Noroeste pela lista RGP; mantido aqui por completo:
REGIOES["Noroeste (RGP-2)"].append("São Sebastião")

# Nomes vindos dos portais -> nome canonico de exibicao
ALIASES = {
    "centro": "Centro Histórico",
    "sao jose": "Vila São José",
    "parque sao sebastiao": "São Sebastião",
    "jardim dona leopoldina": "Jardim Leopoldina",
}


def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c)).strip()


def canonical(nome):
    """Nome de exibicao canonico do bairro (ou None se desconhecido)."""
    k = norm(nome)
    if k in ALIASES:
        return ALIASES[k]
    for bairros in REGIOES.values():
        for b in bairros:
            if norm(b) == k:
                return b
    return None


def bairro_key(nome):
    """Chave de comparacao do bairro; desconhecidos mantem o nome normalizado."""
    c = canonical(nome)
    return norm(c) if c else norm(nome)


def regiao_de_bairro(nome):
    c = canonical(nome)
    if not c:
        return None
    for regiao, bairros in REGIOES.items():
        if c in bairros:
            return regiao
    return None


def bairros_da_regiao(regiao):
    return list(REGIOES.get(regiao, []))


def todos():
    return [b for bairros in REGIOES.values() for b in bairros]
