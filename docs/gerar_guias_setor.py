from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.platypus import BaseDocTemplate, PageTemplate, Frame, Paragraph, Spacer, PageBreak

AZ = colors.HexColor("#1f3a5f")
T = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=22, textColor=AZ, spaceAfter=4)
ST = ParagraphStyle("s", fontName="Helvetica", fontSize=11, textColor=colors.grey, spaceAfter=14)
H = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=13, textColor=AZ, spaceBefore=12, spaceAfter=4)
P = ParagraphStyle("p", fontName="Helvetica", fontSize=11, leading=16, spaceAfter=3)
B = ParagraphStyle("b", parent=P, leftIndent=14, bulletIndent=2)

COMUM = ["Entre em abcsam.pythonanywhere.com/painel com seu usuário. No primeiro acesso, troque a senha provisória.",
         "Comece pelo <b>Dashboard</b> e por <b>Minhas Tarefas</b>: é o que precisa de você hoje.",
         "Se a OS estiver no setor errado ou sem responsável, avise o gerente.",
         "Abra <b>Avisos da Morgana</b>: ela diz o que é seu, o próximo passo e dicas. Marque Feito, Adiar ou Pedir ajuda.",
         "Na fila, registre cada contato com o cliente (atendeu, não atendeu, recado).",
         "O painel só consulta o GSPN. Toda ação no GSPN continua sendo sua."]
SETORES = [
 ("Balcão", "Sua fila: <b>Minha fila GSPN</b>, <b>Fila - Trocas</b> e <b>Trade Up</b>",
  ["<b>Entrada no GSPN (Balcão):</b> OS que existem no SSAM e não têm entrada no GSPN. Dê a entrada; o sistema tira da lista na próxima leitura.",
   "<b>Aguardando reconhecimento:</b> reconheça a OS no GSPN.",
   "<b>Reparo completo:</b> produto pronto. Avise o cliente, entregue e registre a entrega.",
   "<b>Prazos LP x OW:</b> LP (garantia) tem 3 dias; OW (orçamento) dá 7 dias ao cliente."]),
 ("In-Home", "Sua fila: <b>Minha fila GSPN</b> e <b>DTV In-Home (acompanhamento)</b>",
  ["<b>Mesa de orçamentos:</b> apresente o orçamento ao cliente e registre a resposta.",
   "<b>Reparo completo em domicílio:</b> avise o cliente e agende a entrega.",
   "Acompanhe os prazos: dia 2 é urgente, dia 3 é prioridade máxima."]),
 ("Estoque", "Sua fila: <b>Pedidos de peças (GSPN)</b> e <b>Peças aguardando chegada</b>",
  ["<b>Estoque:</b> filtros Loja, Técnico, Técnico sem nome e Todas. Peças com técnico não aparecem na tela principal.",
   "<b>Peças pendentes (GSPN):</b> pedidos parados há 10 dias ou mais, sem OS ou com final MA, MIGU, PEDIDOMA etc. Cobre ou cancele no GSPN.",
   "Peças em técnico sem nome precisam de identificação: avise o gerente."]),
 ("DTV", "Sua fila: <b>Minha fila GSPN</b>",
  ["Atenda primeiro as OS com prazo mais curto.",
   "Se faltar peça, o pedido aparece na fila do Estoque.",
   "Marque a situação (aguardando peça, aguardando cliente, agendado) para o gerente enxergar o andamento."]),
 ("MX (Laboratório)", "Sua fila: <b>Minha fila GSPN</b>",
  ["Atenda primeiro as OS com prazo mais curto.",
   "Se faltar peça, o pedido aparece na fila do Estoque.",
   "Marque a situação (aguardando peça, aguardando cliente, agendado) para o gerente enxergar o andamento."]),
]
def rodape(c, d):
    c.saveState(); c.setFont("Helvetica", 8); c.setFillColor(colors.grey)
    c.drawString(2*cm, 1.2*cm, "ABC SAM - Guia rápido - VERSÃO BETA"); c.restoreState()
S = []
for i, (nome, fila, itens) in enumerate(SETORES):
    S += [Paragraph(f"Guia rápido: {nome}", T), Paragraph("ABC SAM, versão beta. Dúvidas ou erros: fale com o gerente.", ST),
          Paragraph("Onde fica o seu trabalho", H), Paragraph(fila, P), Paragraph("O que fazer no dia a dia", H)]
    S += [Paragraph(x, B, bulletText="•") for x in itens]
    S += [Paragraph("Para todos", H)] + [Paragraph(x, B, bulletText="•") for x in COMUM]
    if i < len(SETORES)-1: S.append(PageBreak())
d = BaseDocTemplate("docs/Guias_rapidos_por_setor_beta.pdf", pagesize=A4, title="ABC SAM - Guias rápidos por setor (beta)")
d.addPageTemplates([PageTemplate(id="p", frames=[Frame(2*cm, 2*cm, A4[0]-4*cm, A4[1]-4*cm)], onPage=rodape)])
d.build(S)
