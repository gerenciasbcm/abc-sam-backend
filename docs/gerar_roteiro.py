from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.platypus import BaseDocTemplate, PageTemplate, Frame, Paragraph, Spacer, Table, TableStyle
AZ = colors.HexColor("#1f3a5f")
T = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=20, textColor=AZ, spaceAfter=2)
ST = ParagraphStyle("s", fontName="Helvetica", fontSize=10.5, textColor=colors.grey, spaceAfter=10)
H = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=12, textColor=AZ, spaceBefore=10, spaceAfter=3)
P = ParagraphStyle("p", fontName="Helvetica", fontSize=10.5, leading=15, spaceAfter=3)
C = ParagraphStyle("c", parent=P, fontSize=9.5, leading=13)
CH = ParagraphStyle("ch", parent=C, fontName="Helvetica-Bold", textColor=colors.white)
passos = [
 ("0:00", "Abertura", "Dashboard", "O painel junta GSPN e SSAM e diz, a cada dia, o que precisa de cada pessoa. Só consulta: nada é alterado no GSPN. Mostre o selo beta e a faixa de frescor dos dados."),
 ("0:45", "O problema que ele resolve", "Dashboard: cards e \"A Morgana percebeu\"", "Prazo vencido, vence hoje, aguardando peça. Mostre Útil / Ignorar: a Morgana aprende com o gerente."),
 ("1:30", "OS por setor, com dono", "Filas GSPN (Balcão, In-Home, Estoque, DTV, MX)", "Todas as OS abertas, em qualquer status, caem no setor certo e são distribuídas em rodízio. Mostre tarefa, responsável e prazo."),
 ("2:15", "Prazos LP x OW", "Prazos LP x OW", "LP: 3 dias. OW: 7 dias para o cliente aprovar. O sistema avisa antes de vencer."),
 ("2:45", "Estoque e peças paradas", "Estoque e Peças pendentes (GSPN)", "Custo real pago no GSPN, filtros Loja / Técnico / Técnico sem nome. Peças pendentes há 10+ dias sem OS vinculada."),
 ("3:30", "Perguntar à Morgana", "Morgana", "Ex.: \"resumo do dia\". Ela responde só com dados do painel e aceita sugestões."),
 ("3:45", "Morgana como gestora", "Avisos da Morgana + registro de contato", "Ela avisa cada pessoa do que é dela, sugere o próximo passo e dicas, e o gerente recebe o resumo da manhã no Teams. Frise: hipóteses, não certezas."),
 ("4:00", "Segurança e perfis", "Usuários", "Cada pessoa vê só o seu setor. Financeiro e administração só com o gerente. Testado por perfil."),
 ("4:30", "Fechamento e próximos passos", "Central de ajuda + Reportar um problema", "Versão beta: manual em PDF e guias por setor já prontos. O retorno dos funcionários entra pelo botão Reportar um problema."),
]
def rod(c, d):
    c.saveState(); c.setFont("Helvetica", 8); c.setFillColor(colors.grey); c.drawString(2*cm, 1.2*cm, "ABC SAM - Roteiro de apresentação - VERSÃO BETA"); c.restoreState()
S = [Paragraph("Roteiro de apresentação: 5 minutos", T), Paragraph("ABC SAM, painel operacional e Morgana. Versão beta.", ST),
     Paragraph("Antes de começar (depois das rotinas das 09:20, 09:40 e 09:52)", H),
     Paragraph("• Computador ligado, app do Claude aberto e Chrome \"Browser 1\" logado no GSPN.<br/>• Em Sincronização, confirme que a leitura de hoje deu certo. No Dashboard, a faixa amarela de dados velhos não deve aparecer.<br/>• Conte as OS abertas: o painel deve bater com o Monitoramento do GSPN (343 em 02/12).<br/>• Abra o painel em janela anônima se quiser mostrar as dicas de boas-vindas.", P),
     Paragraph("Passo a passo", H)]
rows = [[Paragraph(x, CH) for x in ("Tempo","Tema","Tela","O que dizer")]] + [[Paragraph(a, C), Paragraph("<b>%s</b>" % b, C), Paragraph(c, C), Paragraph(d, C)] for a,b,c,d in passos]
t = Table(rows, colWidths=[1.3*cm, 3.2*cm, 4*cm, 8.5*cm], repeatRows=1)
t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),AZ),("GRID",(0,0),(-1,-1),0.4,colors.lightgrey),("VALIGN",(0,0),(-1,-1),"TOP"),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#f2f4f7")])]))
S += [t, Paragraph("Se perguntarem", H),
 Paragraph("<b>Isso altera o GSPN?</b> Não. É só leitura.<br/><b>Quanto custa?</b> Hospedagem gratuita e Morgana sem IA paga: custo zero hoje.<br/><b>E se a leitura falhar?</b> O painel avisa com a faixa amarela e a falha fica registrada em Sincronização.<br/><b>Os funcionários veem dinheiro?</b> Não. O fechamento é só do gerente e isso é testado automaticamente.<br/><b>Por que beta?</b> Está em testes: o retorno da equipe, pelo botão Reportar um problema, define as próximas melhorias.", P)]
d = BaseDocTemplate("docs/Roteiro_apresentacao_ABC_SAM.pdf", pagesize=A4, title="ABC SAM - Roteiro de apresentação")
d.addPageTemplates([PageTemplate(id="p", frames=[Frame(2*cm, 2*cm, A4[0]-4*cm, A4[1]-4*cm)], onPage=rod)]); d.build(S)
