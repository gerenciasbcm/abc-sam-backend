from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.platypus import BaseDocTemplate, PageTemplate, Frame, Paragraph, Spacer, PageBreak, Table, TableStyle, KeepTogether

AZ = colors.HexColor("#1f3a5f"); LAR = colors.HexColor("#d9822b"); CZ = colors.HexColor("#f2f4f7")
H1 = ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=18, textColor=AZ, spaceBefore=6, spaceAfter=8)
H2 = ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=12, textColor=AZ, spaceBefore=10, spaceAfter=3)
P = ParagraphStyle("p", fontName="Helvetica", fontSize=10, leading=14, spaceAfter=5)
B = ParagraphStyle("b", parent=P, leftIndent=14, bulletIndent=2, spaceAfter=2)
CAPA = ParagraphStyle("capa", fontName="Helvetica-Bold", fontSize=32, textColor=AZ, leading=38)
SUB = ParagraphStyle("sub", fontName="Helvetica", fontSize=14, textColor=colors.HexColor("#555555"), leading=20)

def rodape(c, d):
    c.saveState(); c.setFont("Helvetica", 8); c.setFillColor(colors.grey)
    c.drawString(2*cm, 1.2*cm, "ABC SAM - Manual do usuário - VERSÃO BETA")
    c.drawRightString(A4[0]-2*cm, 1.2*cm, f"Página {d.page}"); c.restoreState()

def caixa(txt, cor=LAR):
    t = Table([[Paragraph(txt, P)]], colWidths=[16.6*cm])
    t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,-1),CZ),("LINEBEFORE",(0,0),(0,-1),4,cor),("LEFTPADDING",(0,0),(-1,-1),10),("TOPPADDING",(0,0),(-1,-1),6),("BOTTOMPADDING",(0,0),(-1,-1),4)]))
    return t

def tela(titulo, quem, oque, fazer):
    return KeepTogether([Paragraph(titulo, H2), Paragraph(f"<b>Quem vê:</b> {quem}", P), Paragraph(f"<b>O que é:</b> {oque}", P), Paragraph(f"<b>O que fazer:</b> {fazer}", P)])

S = []
S += [Spacer(1, 5*cm), Paragraph("ABC SAM", CAPA), Paragraph("Painel operacional e Morgana", SUB), Spacer(1, 1*cm),
      Paragraph("Manual do usuário", SUB), Spacer(1, 1.5*cm),
      caixa("<b>VERSÃO BETA.</b> O sistema está em fase de testes e melhora a cada dia. Se algo não funcionar como descrito aqui, ou se faltar alguma informação, avise o gerente. Sua opinião ajuda a corrigir."),
      Spacer(1, 1*cm), Paragraph("Endereço: abcsam.pythonanywhere.com/painel", P), PageBreak()]

S += [Paragraph("1. Como funciona", H1),
 Paragraph("O painel lê o GSPN e o SSAM todos os dias úteis (a leitura é só consulta: nada é alterado no GSPN e nenhuma mensagem é enviada ao cliente). A partir dessa leitura, o sistema separa as OS por setor, calcula os prazos e cria as tarefas de cada pessoa.", P),
 Paragraph("<b>Primeiro acesso:</b> entre com o usuário que o gerente criou e a senha provisória. O sistema pedirá para você trocar a senha na hora. Guarde a nova senha; só o gerente consegue redefini-la.", P),
 Paragraph("<b>Cada pessoa vê só o que é do seu setor.</b> Dados financeiros e administração ficam somente com o gerente.", P),
 Paragraph("2. Telas para todos", H1),
 tela("Dashboard", "todos", "o resumo do que precisa de você hoje. O card \"A Morgana percebeu\" aponta o que merece atenção.", "use <b>Útil</b> ou <b>Ignorar</b> para ela aprender o que importa."),
 tela("Morgana", "todos", "a assistente do sistema. Responde perguntas simples sobre o seu trabalho, por exemplo \"resumo do dia\".", "digite a pergunta e envie. Ela não inventa: responde com o que está no sistema."),
 tela("Minhas Tarefas", "todos", "suas obrigações e pendências do dia.", "conclua a tarefa, peça novo prazo ou avise o gerente se não conseguir."),
 tela("Indicadores", "todos", "os índices Samsung do seu setor, com a meta de cada um.", "quando a meta é batida aparece um parabéns; quando não, uma dica de melhoria."),
 tela("Prazos LP x OW", "todos", "LP é garantia: limite de 3 dias (dia 2 é urgente, dia 3 é prioridade máxima, depois vira EXLTP). OW é orçamento: o cliente tem 7 dias para aprovar.", "acompanhe as OS que estão perto do limite e resolva primeiro as mais urgentes."),
 tela("Avisos da Morgana", "todos (o gerente vê também a leitura da operação)", "mensagens da Morgana sobre o que é seu: OS vencidas, tarefas atrasadas, reparo completo sem aviso ao cliente, OS paradas e dicas avançadas. Ela só levanta hipóteses a partir dos dados e diz que são hipóteses.", "siga o passo sugerido e marque <b>Feito</b>; use <b>Adiar</b> se não der agora ou <b>Pedir ajuda</b> para chamar o gerente. Ative as notificações do navegador para ser avisado com o painel aberto."),
 tela("Registro de contato com o cliente", "quem atende a fila", "botões na linha da OS para anotar o contato (atendeu, não atendeu, recado).", "registre cada tentativa. A Morgana avisa quando o cliente não responde após várias tentativas e para de cobrar o que já foi feito."),
 Paragraph("<b>O que perguntar à Morgana:</b> resumo do dia e da equipe, quem está sobrecarregado, o que vence em uma data, o que mudou desde ontem, por que uma OS atrasa. Se ela errar, escreva \"errado, o certo é ...\": o gerente aprova antes de ela aprender.", P),
 PageBreak(),
 Paragraph("3. Filas de cada setor", H1),
 Paragraph("As OS do GSPN são separadas automaticamente por setor e distribuídas entre as pessoas do setor em rodízio. Cada OS aparece com a tarefa que precisa ser feita, o responsável e o prazo.", P)]
rows = [["Setor","O que cuida"],
 ["Balcão","Entrada no GSPN, OS aguardando reconhecimento, reparo completo (avisar o cliente e entregar), trocas e Trade Up"],
 ["In-Home","Atendimentos em domicílio, reparo completo de OS em domicílio, DTV in-home (acompanhamento)"],
 ["Estoque","Pedidos de peças no GSPN e peças aguardando chegada"],
 ["DTV","OS de TV"],
 ["MX","Laboratório (celulares e outros)"]]
t = Table(rows, colWidths=[3*cm, 13.6*cm]); t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),AZ),("TEXTCOLOR",(0,0),(-1,0),colors.white),("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),("FONTSIZE",(0,0),(-1,-1),9),("GRID",(0,0),(-1,-1),0.4,colors.lightgrey),("VALIGN",(0,0),(-1,-1),"TOP"),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,CZ])])); 
t2 = Table([[Paragraph(str(c), ParagraphStyle("c", fontSize=9, leading=12, textColor=colors.white if i==0 else colors.black, fontName="Helvetica-Bold" if i==0 else "Helvetica")) for c in r] for i, r in enumerate(rows)], colWidths=[3*cm, 13.6*cm]); t2.setStyle(t._tblstyle if hasattr(t,"_tblstyle") else TableStyle([("BACKGROUND",(0,0),(-1,0),AZ),("GRID",(0,0),(-1,-1),0.4,colors.lightgrey),("VALIGN",(0,0),(-1,-1),"TOP"),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,CZ])]))
S += [Spacer(1,6), t2, Spacer(1,8),
 Paragraph("Se uma OS estiver no setor errado, avise o gerente: ele pode mudar o setor dela. Se estiver sem responsável, ela entra no próximo rodízio.", P),
 tela("Mesa de orçamentos", "gerente e In-Home", "OS aguardando a confirmação do custo de reparo.", "apresente o orçamento ao cliente e registre a resposta dele."),
 tela("Entrada no GSPN (Balcão)", "gerente e Balcão", "OS que já existem no SSAM mas ainda não têm entrada no GSPN. Só aparecem OS com até 30 dias.", "dê a entrada no GSPN. Na próxima leitura o sistema confere sozinho e tira a OS da lista."),
 PageBreak(),
 Paragraph("4. Estoque e peças", H1),
 tela("Estoque", "gerente e Estoque", "as peças da loja, com o tempo parado e o prazo de devolução, e o custo real vindo do GSPN. Peças que estão com técnicos <b>não aparecem</b> na tela principal.", "use os filtros: <b>Loja</b>, <b>Técnico</b> (com nome), <b>Técnico sem nome</b> (precisam de identificação) e <b>Todas</b>. Confira o que o GSPN mostra com o que está na prateleira."),
 tela("Peças pendentes (GSPN)", "gerente e Estoque", "peças pedidas ao GSPN que continuam pendentes há 10 dias ou mais, sem OS vinculada ou com final tipo MA, MIGU, PEDIDOMA e nomes de pessoas.", "confira o pedido no GSPN e cobre ou cancele o que não vai chegar. Nada é alterado pelo painel."),
 tela("Descarte (+60 dias)", "somente gerente", "OS com 60 dias ou mais no sistema, contadas desde a abertura. OS de troca não entram.", "decida o destino de cada uma com o gerente."),
 Paragraph("5. Administração (somente gerente)", H1),
 tela("Sincronização GSPN", "gerente", "mostra quando foi a última leitura do GSPN (dias úteis, 09:40) e se deu certo.", "se a leitura falhar, avise: o computador precisa estar ligado, com o Claude aberto e o GSPN logado no Chrome."),
 tela("Resumo da manhã no Teams", "gerente", "mensagem diária no Teams com o panorama da operação, enviada após a leitura do GSPN.", "no Teams, no canal desejado, crie um fluxo (Workflows) \"Publicar em um canal quando uma solicitação de webhook for recebida\", copie o link e cole em Sincronização GSPN > Resumo da manhã no Teams. Use Testar para conferir. Para avisos individuais, em Sincronização GSPN > Avisos pessoais no Teams, crie um Workflow \"Publicar em um chat quando uma solicitação de webhook for recebida\" por pessoa (escolhendo o chat dela) e cole o link ao lado do nome. Depois de cada leitura, cada um recebe só os avisos dele."),
 tela("Usuários", "gerente", "as pessoas com acesso ao sistema.", "crie logins, mude o setor de cada pessoa e redefina senhas. Nomes e códigos são validados: o sistema avisa em vermelho o que estiver errado."),
 PageBreak(),
 Paragraph("6. Dúvidas comuns", H1),
 Paragraph("<b>Minha OS não aparece.</b> A leitura roda uma vez por dia. OS abertas depois das 09:40 aparecem no dia seguinte.", P),
 Paragraph("<b>A OS está no setor errado.</b> Avise o gerente para mudar o setor.", P),
 Paragraph("<b>Esqueci a senha.</b> Peça ao gerente para redefinir; você troca no próximo acesso.", P),
 Paragraph("<b>O painel mexe no GSPN?</b> Não. Ele só consulta. Toda ação no GSPN continua sendo feita por você.", P),
 Paragraph("<b>Encontrei um erro.</b> Anote a tela, o que fez e o que apareceu, e envie ao gerente. É isso que melhora a versão beta.", P),
 Spacer(1,12), caixa("<b>Lembrete:</b> esta é uma versão beta. Telas, nomes e regras podem mudar. Este manual será atualizado junto.")]

d = BaseDocTemplate("docs/Manual_ABC_SAM_beta.pdf", pagesize=A4, title="ABC SAM - Manual do usuário (beta)", author="ABC SAM")
d.addPageTemplates([PageTemplate(id="p", frames=[Frame(2*cm, 2*cm, A4[0]-4*cm, A4[1]-4*cm)], onPage=rodape)])
d.build(S)
