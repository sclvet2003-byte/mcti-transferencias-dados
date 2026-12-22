"""
Coleta os instrumentos de repasse do MCTI no TransfereGov e grava, em dados/:

  teds.csv            TEDs em que o MCTI é a unidade descentralizadora (quem repassa),
                      pela API pública do módulo TED.
  transferencias.csv  Convênios, contratos de repasse, termos de fomento, de colaboração,
                      de parceria e de cooperação com órgão superior 24000 (MCTI),
                      pelos arquivos abertos do módulo de transferências discricionárias
                      (antigo SICONV). Inclui as unidades vinculadas, menos o CNPq: veja a coluna Orgao.
  orcamento.csv       Orçamento das ações do filtro no exercício atual (LOA, atualizado,
                      empenhado, pago e saldos), por unidade orçamentária e grupo de despesa,
                      pelo arquivo Orçamento da Despesa do Portal da Transparência (CGU).
  emendas.csv         Emendas parlamentares nas ações do filtro (coluna Impositiva: Sim/Não).
  orcamento_emendas.csv  Por ação do exercício: total e parte de emendas impositivas.
  data_carga.txt      data da carga na fonte e data/hora desta coleta.

Só dados públicos. Dados bancários e endereço do proponente não entram.
Adaptado de sistac-dados-ted (coleta_ted.py e coleta_convenios.py).

Uso: python3 scripts/coleta_mcti.py [pasta_com_zips]
Sem argumento, baixa os .zip numa pasta temporária.
"""

import csv
import io
import json
import os
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone, timedelta

# ---------------------------------------------------------------- configuração
SIGLAS_TED = ['MCTI']          # unidades descentralizadoras (quem repassa) nos TEDs
COD_ORGAO_SUP = '24000'        # Ministério da Ciência, Tecnologia e Inovação no SICONV
ACOES_FILTRO = ['6702', '20UP']  # só estas ações orçamentárias entram; [] = todas

# unidades que não entram: CNPq (24201 = código no orçamento; 20501 = código no SICONV)
UOS_EXCLUIDAS = ['24201']
ORGAOS_EXCLUIDOS_SICONV = ['20501']
# emendas de execução obrigatória: individuais e de bancada (as de comissão não são)
TIPOS_IMPOSITIVOS = ('emenda individual', 'emenda de bancada')

API_TED = 'https://api.transferegov.gestao.gov.br/ted/'
URL_ZIP = 'https://api-publica.transferegov.gestao.gov.br/downloads/dadosgov/'
ARQUIVOS = ['siconv_programa', 'siconv_programa_proposta', 'siconv_proposta',
            'siconv_convenio', 'siconv_emenda', 'data_carga_siconv']
PASTA = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'dados')
UA = {'User-Agent': 'mcti-transferencias-dados'}
URL_ORCAMENTO = ('https://dadosabertos-download.cgu.gov.br/PortalDaTransparencia/saida/'
                 'orcamento-despesa/{ano}_OrcamentoDespesa.zip')
URLS_EMENDAS = [
    'https://dadosabertos-download.cgu.gov.br/PortalDaTransparencia/saida/emendas-parlamentares/EmendasParlamentares.zip',
    'https://portaldatransparencia.gov.br/download-de-dados/emendas-parlamentares/UNICO',
]


# ---------------------------------------------------------------- utilidades
def abre(url, timeout=120):
    for tentativa in range(4):          # a API do TransfereGov oscila (timeout, 502/503)
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout)
        except OSError:
            if tentativa == 3:
                raise
            time.sleep(30 * (tentativa + 1))


def api(tabela, **filtros):
    """Consulta a API TED (PostgREST), paginando de 1.000 em 1.000."""
    linhas, offset = [], 0
    while True:
        q = dict(filtros, limit='1000', offset=str(offset))
        with abre(API_TED + tabela + '?' + urllib.parse.urlencode(q, safe='(),.*')) as r:
            pagina = json.load(r)
        linhas += pagina
        if len(pagina) < 1000:
            return linhas
        offset += 1000


def api_in(tabela, campo, valores, **filtros):
    """Consulta campo=in.(...) em lotes, para a URL não ficar longa demais."""
    valores = sorted(set(str(v) for v in valores if v is not None))
    linhas = []
    for i in range(0, len(valores), 100):
        lote = ','.join(valores[i:i + 100])
        linhas += api(tabela, **{campo: f'in.({lote})'}, **filtros)
    return linhas


def baixa_zips(pasta):
    for nome in ARQUIVOS:
        destino = os.path.join(pasta, nome + '.zip')
        for tentativa in range(3):
            try:
                with abre(URL_ZIP + nome + '.zip', timeout=900) as resp, open(destino, 'wb') as f:
                    while bloco := resp.read(1 << 20):
                        f.write(bloco)
                break
            except OSError:
                if tentativa == 2:
                    raise
                time.sleep(60)


def linhas_zip(pasta, nome):
    """Lê o .csv de dentro do .zip sem descompactar em disco."""
    with zipfile.ZipFile(os.path.join(pasta, nome + '.zip')) as z:
        with z.open(z.namelist()[0]) as bruto:
            yield from csv.DictReader(io.TextIOWrapper(bruto, encoding='utf-8-sig', newline=''),
                                      delimiter=';')


def data_br(valor):
    """dd/mm/aaaa -> aaaa-mm-dd; datas absurdas (ano fora de 1900-2100) viram vazio."""
    if not valor:
        return ''
    d, m, a = valor[:10].split('/')
    return f'{a}-{m}-{d}' if '1900' <= a <= '2100' else ''


def data_iso(valor):
    valor = (valor or '')[:10]
    return valor if valor and '1900' <= valor[:4] <= '2100' else ''


def numero_br(valor):
    return valor.replace(',', '.') if valor else ''


def grava_csv(nome, colunas, registros):
    """CSV com vírgula, ponto decimal e datas ISO; o Power Query converte com cultura en-US."""
    os.makedirs(PASTA, exist_ok=True)
    caminho = os.path.join(PASTA, nome)
    with open(caminho + '.tmp', 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=colunas, extrasaction='ignore')
        w.writeheader()
        for reg in registros:
            w.writerow({k: ('' if v is None else v) for k, v in reg.items()})
    os.replace(caminho + '.tmp', caminho)


# ---------------------------------------------------------------- TEDs
COLUNAS_TED = ['Instrumento', 'NumeroTED', 'AnoTED', 'IdPlanoAcao', 'AnoPlano', 'SituacaoPlano',
               'SituacaoTermo', 'UnidadeDescentralizadora', 'SiglaRecebedora', 'UnidadeRecebedora',
               'SiglaExecutora', 'CodigoPrograma', 'Programa', 'AcaoOrcamentaria', 'DescricaoAcao',
               'Objeto', 'ValorTotal',
               'ValorBeneficiarioEspecifico', 'ValorChamamentoPublico', 'VigenciaInicio',
               'VigenciaFim', 'DataAssinatura', 'ProcessoSEI', 'NumeroNS']


def coleta_teds():
    programas = {}
    for sigla in SIGLAS_TED:
        for p in api('programa', sigla_unidade_descentralizadora=f'eq.{sigla}',
                     select='id_programa,tx_codigo_programa,tx_nome_programa,sigla_unidade_descentralizadora'):
            programas[p['id_programa']] = p
    if not programas:
        sys.exit('Nenhum programa de TED encontrado para ' + ', '.join(SIGLAS_TED) + '; arquivos mantidos.')

    planos = api_in('plano_acao', 'id_programa', programas.keys(),
                    select='id_plano_acao,id_programa,sigla_unidade_descentralizada,unidade_descentralizada,'
                           'sigla_unidade_responsavel_execucao,vl_total_plano_acao,vl_beneficiario_especifico,'
                           'vl_chamamento_publico,dt_inicio_vigencia,dt_fim_vigencia,tx_objeto_plano_acao,'
                           'tx_situacao_plano_acao,aa_ano_plano_acao,sq_instrumento,aa_instrumento')
    acoes = {}
    for a in api_in('programa_acao_orcamentaria', 'id_programa', programas.keys()):
        lista = acoes.setdefault(a['id_programa'], [])
        cod = (a['tx_codigo_acao_orcamentaria'] or '').strip().upper()
        if cod and cod not in [x[0] for x in lista]:
            lista.append((cod, (a['tx_descricao_acao_orcamentaria'] or '').strip()))
    termos = {}
    for t in api_in('termo_execucao', 'id_plano_acao', [p['id_plano_acao'] for p in planos]):
        termos.setdefault(t['id_plano_acao'], t)

    regs = []
    for pl in planos:
        if ACOES_FILTRO and not any(a[0] in ACOES_FILTRO for a in acoes.get(pl['id_programa'], [])):
            continue
        pr = programas[pl['id_programa']]
        te = termos.get(pl['id_plano_acao'], {})
        regs.append({
            'Instrumento': 'TED',
            'NumeroTED': pl['sq_instrumento'],
            'AnoTED': pl['aa_instrumento'],
            'IdPlanoAcao': pl['id_plano_acao'],
            'AnoPlano': pl['aa_ano_plano_acao'],
            'SituacaoPlano': pl['tx_situacao_plano_acao'],
            'SituacaoTermo': te.get('tx_situacao_termo'),
            'UnidadeDescentralizadora': pr['sigla_unidade_descentralizadora'],
            'SiglaRecebedora': pl['sigla_unidade_descentralizada'],
            'UnidadeRecebedora': pl['unidade_descentralizada'],
            'SiglaExecutora': pl['sigla_unidade_responsavel_execucao'],
            'CodigoPrograma': pr['tx_codigo_programa'],
            'Programa': (pr['tx_nome_programa'] or '').replace('\u200b', '').strip(),
            'AcaoOrcamentaria': ' / '.join(a[0] for a in acoes.get(pl['id_programa'], [])),
            'DescricaoAcao': ' / '.join(a[1] for a in acoes.get(pl['id_programa'], [])),
            'Objeto': (pl['tx_objeto_plano_acao'] or '').strip(),
            'ValorTotal': pl['vl_total_plano_acao'],
            'ValorBeneficiarioEspecifico': pl['vl_beneficiario_especifico'],
            'ValorChamamentoPublico': pl['vl_chamamento_publico'],
            'VigenciaInicio': data_iso(pl['dt_inicio_vigencia']),
            'VigenciaFim': data_iso(pl['dt_fim_vigencia']),
            'DataAssinatura': data_iso(te.get('dt_assinatura_termo')),
            'ProcessoSEI': te.get('tx_num_processo_sei'),
            'NumeroNS': te.get('tx_numero_ns_termo'),
        })
    regs.sort(key=lambda r: (-(r['AnoPlano'] or 0), r['IdPlanoAcao']))
    # nomes das ações usadas pelo MCTI, para descrever também as transferências
    nomes = {}
    for lista in acoes.values():
        for cod, desc in lista:
            if desc:
                nomes.setdefault(cod, desc)
    return regs, len(programas), nomes


# ---------------------------------------------------------------- discricionárias
COLUNAS_TRANSF = ['Instrumento', 'NrConvenio', 'NrProposta', 'Orgao', 'CodOrgao', 'CodPrograma',
                  'Programa', 'AcaoOrcamentaria', 'DescricaoAcao', 'ProgramaPPA', 'Proponente', 'CNPJProponente', 'NaturezaJuridica', 'UF', 'Municipio',
                  'Objeto', 'Situacao', 'Subsituacao', 'InstrumentoAtivo', 'NrProcesso',
                  'DataAssinatura', 'DataPublicacao', 'VigenciaInicio', 'VigenciaFim',
                  'ValorGlobal', 'ValorRepasse', 'ValorContrapartida', 'ValorEmpenhado',
                  'ValorDesembolsado', 'ValorSaldoConta', 'QtdTA', 'QtdProrroga',
                  'Emenda', 'NrEmendas', 'Parlamentares', 'ValorEmendas']

NOME_MODALIDADE = {
    'CONVENIO': 'Convênio', 'CONTRATO DE REPASSE': 'Contrato de repasse',
    'TERMO DE FOMENTO': 'Termo de fomento', 'TERMO DE COLABORACAO': 'Termo de colaboração',
    'TERMO DE PARCERIA': 'Termo de parceria', 'TERMO DE COOPERACAO': 'Termo de cooperação',
}


def coleta_discricionarias(pasta, nomes_acao):
    propostas = {}
    for p in linhas_zip(pasta, 'siconv_proposta'):
        if p['COD_ORGAO_SUP'] == COD_ORGAO_SUP and p['COD_ORGAO'] not in ORGAOS_EXCLUIDOS_SICONV:
            propostas[p['ID_PROPOSTA']] = p

    prog_da_proposta = {}
    for pp in linhas_zip(pasta, 'siconv_programa_proposta'):
        if pp['ID_PROPOSTA'] in propostas:
            prog_da_proposta.setdefault(pp['ID_PROPOSTA'], pp['ID_PROGRAMA'])
    precisa = set(prog_da_proposta.values())
    programas = {}
    for pg in linhas_zip(pasta, 'siconv_programa'):
        if pg['ID_PROGRAMA'] in precisa:
            programas.setdefault(pg['ID_PROGRAMA'], pg)

    # emendas parlamentares ligadas a cada proposta (arquivo siconv_emenda)
    emendas = {}
    try:
        for e in linhas_zip(pasta, 'siconv_emenda'):
            if e.get('ID_PROPOSTA') not in propostas:
                continue
            d = emendas.setdefault(e['ID_PROPOSTA'], {'nr': [], 'parl': [], 'valor': 0.0})
            nr = (e.get('NR_EMENDA') or '').strip()
            parl = (e.get('NOME_PARLAMENTAR') or '').strip()
            if nr and nr not in d['nr']:
                d['nr'].append(nr)
            if parl and parl not in d['parl']:
                d['parl'].append(parl)
            v = (e.get('VALOR_REPASSE_EMENDA') or '').replace(',', '.')
            try:
                d['valor'] += float(v) if v else 0.0
            except ValueError:
                pass
    except (OSError, KeyError, zipfile.BadZipFile) as erro:
        print('aviso: siconv_emenda não lido:', erro)

    regs, vistos = [], set()
    for c in linhas_zip(pasta, 'siconv_convenio'):
        prop = propostas.get(c['ID_PROPOSTA'])
        if prop is None or c['NR_CONVENIO'] in vistos:
            continue
        vistos.add(c['NR_CONVENIO'])
        prog = programas.get(prog_da_proposta.get(c['ID_PROPOSTA']), {})
        mod = prop['MODALIDADE'] or prog.get('MODALIDADE_PROGRAMA', '')
        acao_bruta = (prog.get('ACAO_ORCAMENTARIA') or '').strip()   # 8 caracteres: programa PPA + ação
        acao = (acao_bruta[4:] if len(acao_bruta) == 8 else acao_bruta).upper()
        if ACOES_FILTRO and acao not in ACOES_FILTRO:
            continue
        regs.append({
            'Instrumento': NOME_MODALIDADE.get(mod, mod.capitalize() or 'Não informado'),
            'NrConvenio': c['NR_CONVENIO'],
            'NrProposta': prop['NR_PROPOSTA'],
            'Orgao': prop['DESC_ORGAO'],
            'CodOrgao': prop['COD_ORGAO'],
            'CodPrograma': prog.get('COD_PROGRAMA', ''),
            'Programa': prog.get('NOME_PROGRAMA', ''),
            'AcaoOrcamentaria': acao,
            'DescricaoAcao': 'Não informada na fonte' if acao == 'XXXX' else nomes_acao.get(acao, ''),
            'ProgramaPPA': acao_bruta[:4] if len(acao_bruta) == 8 else '',
            'Proponente': prop['NM_PROPONENTE'],
            'CNPJProponente': prop['IDENTIF_PROPONENTE'],
            'NaturezaJuridica': prop['NATUREZA_JURIDICA'],
            'UF': prop['UF_PROPONENTE'],
            'Municipio': prop['MUNIC_PROPONENTE'],
            'Objeto': (prop['OBJETO_PROPOSTA'] or '').strip(),
            'Situacao': c['SIT_CONVENIO'],
            'Subsituacao': c['SUBSITUACAO_CONV'],
            'InstrumentoAtivo': 'Sim' if c['INSTRUMENTO_ATIVO'] == 'SIM' else 'Não',
            'NrProcesso': c['NR_PROCESSO'],
            'DataAssinatura': data_br(c['DIA_ASSIN_CONV']),
            'DataPublicacao': data_br(c['DIA_PUBL_CONV']),
            'VigenciaInicio': data_br(c['DIA_INIC_VIGENC_CONV']),
            'VigenciaFim': data_br(c['DIA_FIM_VIGENC_CONV']),
            'ValorGlobal': numero_br(c['VL_GLOBAL_CONV']),
            'ValorRepasse': numero_br(c['VL_REPASSE_CONV']),
            'ValorContrapartida': numero_br(c['VL_CONTRAPARTIDA_CONV']),
            'ValorEmpenhado': numero_br(c['VL_EMPENHADO_CONV']),
            'ValorDesembolsado': numero_br(c['VL_DESEMBOLSADO_CONV']),
            'ValorSaldoConta': numero_br(c['VL_SALDO_CONTA']),
            'QtdTA': c['QTD_TA'],
            'QtdProrroga': c['QTD_PRORROGA'],
            'Emenda': 'Sim' if c['ID_PROPOSTA'] in emendas else 'Não',
            'NrEmendas': ' / '.join(emendas.get(c['ID_PROPOSTA'], {}).get('nr', [])),
            'Parlamentares': ' / '.join(emendas.get(c['ID_PROPOSTA'], {}).get('parl', [])),
            'ValorEmendas': round(emendas[c['ID_PROPOSTA']]['valor'], 2) if c['ID_PROPOSTA'] in emendas else '',
        })
    if not regs:
        sys.exit(f'Nenhum instrumento do órgão {COD_ORGAO_SUP} (ações {ACOES_FILTRO}) encontrado; arquivos mantidos.')
    regs.sort(key=lambda r: (r['DataAssinatura'] or '0000', r['NrConvenio']), reverse=True)
    data_carga = next(linhas_zip(pasta, 'data_carga_siconv'))['data_carga']
    return regs, len(propostas), data_carga


# ---------------------------------------------------------------- orçamento (LOA)
COLUNAS_ORC = ['Exercicio', 'CodUO', 'UnidadeOrcamentaria', 'CodPrograma', 'Programa',
               'AcaoOrcamentaria', 'DescricaoAcao', 'GND', 'GrupoDespesa',
               'OrcamentoInicialLOA', 'OrcamentoAtualizado', 'Empenhado', 'Pago',
               'SaldoAEmpenhar', 'EmpenhadoAPagar', 'PercEmpenhado', 'PercPago']


def valor_br(v):
    v = (v or '').strip()
    return float(v.replace('.', '').replace(',', '.')) if v else 0.0


def coleta_orcamento():
    """Soma o Orçamento da Despesa do exercício atual (ou do anterior, no começo do ano,
    enquanto o arquivo novo não sai) por UO, ação e grupo de despesa."""
    ano = datetime.now(timezone(timedelta(hours=-3))).year
    for exercicio in (ano, ano - 1):
        destino = os.path.join(tempfile.mkdtemp(prefix='orc_'), 'orc.zip')
        try:
            with abre(URL_ORCAMENTO.format(ano=exercicio), timeout=300) as resp, open(destino, 'wb') as f:
                f.write(resp.read())
            break
        except OSError:
            continue
    else:
        raise OSError('arquivo do Orçamento da Despesa indisponível')

    grupos = {}
    with zipfile.ZipFile(destino) as z:
        with z.open(z.namelist()[0]) as bruto:
            for c in csv.reader(io.TextIOWrapper(bruto, encoding='latin-1', newline=''), delimiter=';'):
                if len(c) < 25 or c[1] != COD_ORGAO_SUP or c[5].strip() in UOS_EXCLUIDAS:
                    continue
                acao = c[13].strip().upper()
                if ACOES_FILTRO and acao not in ACOES_FILTRO:
                    continue
                chave = (c[0], c[5], c[11], acao, c[17])
                g = grupos.setdefault(chave, {
                    'Exercicio': c[0], 'CodUO': c[5], 'UnidadeOrcamentaria': c[6].strip(),
                    'CodPrograma': c[11], 'Programa': c[12].strip(),
                    'AcaoOrcamentaria': acao, 'DescricaoAcao': c[14].strip(),
                    'GND': c[17], 'GrupoDespesa': c[18].strip(),
                    'OrcamentoInicialLOA': 0.0, 'OrcamentoAtualizado': 0.0, 'Empenhado': 0.0, 'Pago': 0.0})
                g['OrcamentoInicialLOA'] += valor_br(c[21])
                g['OrcamentoAtualizado'] += valor_br(c[22])
                g['Empenhado'] += valor_br(c[23])
                g['Pago'] += valor_br(c[24])
    regs = []
    for g in grupos.values():
        atual = g['OrcamentoAtualizado']
        g['SaldoAEmpenhar'] = atual - g['Empenhado']
        g['EmpenhadoAPagar'] = g['Empenhado'] - g['Pago']
        g['PercEmpenhado'] = round(g['Empenhado'] / atual * 100, 1) if atual else ''
        g['PercPago'] = round(g['Pago'] / atual * 100, 1) if atual else ''
        for k in ('OrcamentoInicialLOA', 'OrcamentoAtualizado', 'Empenhado', 'Pago',
                  'SaldoAEmpenhar', 'EmpenhadoAPagar'):
            g[k] = round(g[k], 2)
        regs.append(g)
    regs.sort(key=lambda r: (r['AcaoOrcamentaria'], r['CodUO'], r['GND']))
    return regs


# ---------------------------------------------------------------- emendas (Portal da Transparência)
COLUNAS_EMENDAS = ['Ano', 'CodigoEmenda', 'NumeroEmenda', 'TipoEmenda', 'Autor', 'Localidade', 'UF',
                   'Municipio', 'CodPrograma', 'Programa', 'AcaoOrcamentaria', 'DescricaoAcao',
                   'Empenhado', 'Liquidado', 'Pago', 'RestosAPagarInscritos',
                   'RestosAPagarCancelados', 'RestosAPagarPagos', 'Impositiva']


def _norm(t):
    import unicodedata
    t = unicodedata.normalize('NFKD', t or '').encode('ascii', 'ignore').decode().lower()
    return ' '.join(t.replace('_', ' ').split())


def _coluna(cab, *partes, evita=()):
    """Acha a coluna cujo nome contém todas as partes (sem acento, minúsculas)."""
    for c in cab:
        n = _norm(c)
        if all(p in n for p in partes) and not any(x in n for x in evita):
            return c
    return None


def coleta_emendas():
    """Emendas parlamentares executadas nas ações do filtro (arquivo único do Portal)."""
    destino = os.path.join(tempfile.mkdtemp(prefix='em_'), 'em.zip')
    for url in URLS_EMENDAS:
        try:
            with abre(url, timeout=600) as resp, open(destino, 'wb') as f:
                while bloco := resp.read(1 << 20):
                    f.write(bloco)
            zipfile.ZipFile(destino).close()
            break
        except (OSError, zipfile.BadZipFile):
            continue
    else:
        raise OSError('arquivo de emendas parlamentares indisponível')

    with zipfile.ZipFile(destino) as z:
        nome = [n for n in z.namelist() if n.lower().endswith('.csv')][0]
        amostra = z.open(nome).read(1 << 20)
        try:
            amostra.decode('utf-8')
            cod = 'utf-8-sig'
        except UnicodeDecodeError:
            cod = 'latin-1'
        with z.open(nome) as bruto:
            leitor = csv.DictReader(io.TextIOWrapper(bruto, encoding=cod, newline=''), delimiter=';')
            cab = leitor.fieldnames or []
            print('emendas: colunas da fonte =', cab)
            col = {
                'Ano': next((c for c in cab if _norm(c).startswith('ano')), None),
                'CodigoEmenda': _coluna(cab, 'codigo', 'emenda', evita=('autor',)),
                'NumeroEmenda': _coluna(cab, 'numero', 'emenda'),
                'TipoEmenda': _coluna(cab, 'tipo', 'emenda'),
                'Autor': _coluna(cab, 'nome', 'autor') or _coluna(cab, 'autor', evita=('codigo',)),
                'Localidade': _coluna(cab, 'localidade'),
                'UF': _coluna(cab, 'uf', evita=('codigo',)),
                'Municipio': _coluna(cab, 'municipio', evita=('codigo',)),
                'CodPrograma': _coluna(cab, 'codigo', 'programa'),
                'Programa': _coluna(cab, 'nome', 'programa'),
                'AcaoOrcamentaria': _coluna(cab, 'codigo', 'acao'),
                'DescricaoAcao': _coluna(cab, 'nome', 'acao'),
                'Empenhado': _coluna(cab, 'valor', 'empenhado'),
                'Liquidado': _coluna(cab, 'valor', 'liquidado'),
                'Pago': _coluna(cab, 'valor', 'pago', evita=('restos',)),
                'RestosAPagarInscritos': _coluna(cab, 'restos', 'inscrit'),
                'RestosAPagarCancelados': _coluna(cab, 'restos', 'cancelad'),
                'RestosAPagarPagos': _coluna(cab, 'restos', 'pagos'),
            }
            col_orgao = _coluna(cab, 'orgao', evita=('nome',))
            if not col['AcaoOrcamentaria']:
                raise OSError('coluna de ação não encontrada no arquivo de emendas')
            valores = ('Empenhado', 'Liquidado', 'Pago', 'RestosAPagarInscritos',
                       'RestosAPagarCancelados', 'RestosAPagarPagos')
            regs = []
            for e in leitor:
                acao = (e.get(col['AcaoOrcamentaria']) or '').strip().upper()
                if ACOES_FILTRO and acao not in ACOES_FILTRO:
                    continue
                if col_orgao and (e.get(col_orgao) or '').strip()[:2] not in ('24', ''):
                    continue
                r = {k: (e.get(c) or '').strip() if c else '' for k, c in col.items()}
                r['AcaoOrcamentaria'] = acao
                r['Impositiva'] = 'Sim' if _norm(r['TipoEmenda']).startswith(TIPOS_IMPOSITIVOS) else 'Não'
                for k in valores:
                    r[k] = round(valor_br(r[k]), 2) if r[k] else 0.0
                regs.append(r)
    regs.sort(key=lambda r: (r['Ano'], r['AcaoOrcamentaria'], -r['Empenhado']), reverse=False)
    regs.sort(key=lambda r: r['Ano'], reverse=True)
    return regs


# ---------------------------------------------------------------- orçamento x emendas impositivas
COLUNAS_ORC_EM = ['Exercicio', 'AcaoOrcamentaria', 'DescricaoAcao', 'OrcamentoAtualizado',
                  'Empenhado', 'Pago', 'QtdEmendasImpositivas', 'EmpenhadoEmendasImpositivas',
                  'PagoEmendasImpositivas', 'PercEmpenhadoEmendas']

def resume_impositivas(orc, emendas):
    """Por ação do exercício: total da ação e a parte executada por emendas impositivas.
    O arquivo de emendas não traz a unidade orçamentária nem o valor autorizado na LOA."""
    acoes = {}
    for o in orc:
        a = acoes.setdefault((o['Exercicio'], o['AcaoOrcamentaria']), {
            'Exercicio': o['Exercicio'], 'AcaoOrcamentaria': o['AcaoOrcamentaria'],
            'DescricaoAcao': o['DescricaoAcao'], 'OrcamentoAtualizado': 0.0, 'Empenhado': 0.0,
            'Pago': 0.0, 'EmpenhadoEmendasImpositivas': 0.0, 'PagoEmendasImpositivas': 0.0,
            'codigos': set()})
        for k in ('OrcamentoAtualizado', 'Empenhado', 'Pago'):
            a[k] += o[k]
    for e in emendas:
        a = acoes.get((e['Ano'], e['AcaoOrcamentaria']))
        if a is None or e['Impositiva'] != 'Sim':
            continue
        a['codigos'].add(e['CodigoEmenda'])
        a['EmpenhadoEmendasImpositivas'] += e['Empenhado']
        a['PagoEmendasImpositivas'] += e['Pago']
    regs = []
    for a in acoes.values():
        a['QtdEmendasImpositivas'] = len(a['codigos'])
        a['PercEmpenhadoEmendas'] = (round(a['EmpenhadoEmendasImpositivas'] / a['Empenhado'] * 100, 1)
                                     if a['Empenhado'] else '')
        for k in ('OrcamentoAtualizado', 'Empenhado', 'Pago',
                  'EmpenhadoEmendasImpositivas', 'PagoEmendasImpositivas'):
            a[k] = round(a[k], 2)
        regs.append(a)
    return sorted(regs, key=lambda r: r['AcaoOrcamentaria'])

# ---------------------------------------------------------------- principal
def main():
    pasta = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix='siconv_')
    if len(sys.argv) == 1:
        baixa_zips(pasta)

    # tudo é coletado antes de gravar: se uma parte falhar, nenhum arquivo muda
    teds, n_prog, nomes_acao = coleta_teds()
    transf, n_prop, data_carga = coleta_discricionarias(pasta, nomes_acao)

    grava_csv('teds.csv', COLUNAS_TED, teds)
    grava_csv('transferencias.csv', COLUNAS_TRANSF, transf)
    # o orçamento vem de outra fonte (CGU): se ela falhar, os outros arquivos seguem
    orc, em = [], []
    try:
        orc = coleta_orcamento()
        if orc:
            grava_csv('orcamento.csv', COLUNAS_ORC, orc)
        aviso_orc = f'orçamento: {len(orc)} linhas'
    except (OSError, zipfile.BadZipFile) as erro:
        aviso_orc = f'orçamento não atualizado ({erro}); arquivo anterior mantido'
    try:
        em = coleta_emendas()
        if em:
            grava_csv('emendas.csv', COLUNAS_EMENDAS, em)
        aviso_em = f'emendas: {len(em)} linhas'
    except (OSError, zipfile.BadZipFile, IndexError) as erro:
        aviso_em = f'emendas não atualizadas ({erro}); arquivo anterior mantido'
    if orc and em:
        grava_csv('orcamento_emendas.csv', COLUNAS_ORC_EM, resume_impositivas(orc, em))
    agora = datetime.now(timezone(timedelta(hours=-3))).strftime('%Y-%m-%d %H:%M')
    with open(os.path.join(PASTA, 'data_carga.txt'), 'w', encoding='utf-8') as f:
        f.write(f'coleta: {agora} (Brasília)\ncarga do SICONV na fonte: {data_carga}\n')

    por_tipo = {}
    for r in transf:
        por_tipo[r['Instrumento']] = por_tipo.get(r['Instrumento'], 0) + 1
    print(f'TEDs: {len(teds)} planos em {n_prog} programas | '
          f'discricionárias: {len(transf)} instrumentos de {n_prop} propostas {por_tipo} | '
          f'carga na fonte: {data_carga} | {aviso_orc} | {aviso_em}')
    com_emenda = sum(1 for r in transf if r['Emenda'] == 'Sim')
    print(f'transferências com emenda: {com_emenda}')


if __name__ == '__main__':
    main()
