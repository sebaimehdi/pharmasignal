"""Documents de test imitant une fiche BDPM (HTML) et un PDF « product information » EMA."""
import io

BDPM_HTML = """<html><head><title>GLUCOPHAGE</title><script>var x = 1;</script></head><body>
<nav>Accueil | Téléchargement</nav>
<h1>GLUCOPHAGE 850 mg, comprimé pelliculé</h1>
<div>Résumé des caractéristiques du produit | Notice</div>
<h2>Sommaire du résumé des caractéristiques du produit</h2>
<ul>
 <li><a href="#1">1. DENOMINATION DU MEDICAMENT</a></li>
 <li><a href="#4.3">4.3. Contre-indications</a></li>
 <li><a href="#4.8">4.8. Effets indésirables</a></li>
</ul>
<h2>Résumé des Caractéristiques du Produit</h2>
<p>ANSM - Mis à jour le : 10/02/2026</p>
<h3>1. DENOMINATION DU MEDICAMENT</h3><p>GLUCOPHAGE 850 mg, comprimé pelliculé</p>
<h3>2. COMPOSITION QUALITATIVE ET QUANTITATIVE</h3><p>Chlorhydrate de metformine 850 mg</p>
<h3>4. DONNEES CLINIQUES</h3>
<h4>4.1. Indications thérapeutiques</h4><p>Traitement du diabète de type 2.</p>
<h4>4.3. Contre-indications</h4><p>Acidocétose diabétique. Insuffisance rénale sévère.</p>
<h4>4.4. Mises en garde spéciales et précautions d'emploi</h4>
<p>Acidose lactique : complication métabolique très rare mais grave.</p>
<h4>4.8. Effets indésirables</h4>
<p>Les effets les plus fréquents sont les troubles digestifs :</p>
<p>1. Nausées, vomissements, diarrhée.</p>
<p>2. Très rare : acidose lactique, diminution de l'absorption de la vitamine B12.</p>
<h4>4.9. Surdosage</h4><p>Un surdosage peut entraîner une acidose lactique.</p>
<h3>5. PROPRIETES PHARMACOLOGIQUES</h3><p>Biguanide.</p>
<h2>Sommaire de la notice</h2>
<h3>NOTICE</h3>
<p>1. Qu'est-ce que GLUCOPHAGE et dans quels cas est-il utilisé ?</p>
<p>4. Quels sont les effets indésirables éventuels ?</p>
</body></html>"""

FICHE_SANS_RCP = """<html><body><h1>OZEMPIC 0,25 mg, solution injectable</h1>
<p>Le RCP et la notice de ce médicament sont disponibles sur le site de l'Agence européenne.</p>
</body></html>"""

EMA_LINES = [
    "ANNEXE I",
    "RÉSUMÉ DES CARACTÉRISTIQUES DU PRODUIT",
    "1. DÉNOMINATION DU MÉDICAMENT",
    "Ozempic 0,25 mg solution injectable en stylo prérempli",
    "4. DONNÉES CLINIQUES",
    "4.1 Indications thérapeutiques",
    "Diabète de type 2 insuffisamment contrôlé.",
    "4.4 Mises en garde spéciales et précautions d'emploi",
    "Pancréatite aiguë : des cas ont été observés avec les agonistes du GLP-1.",
    "4.8 Effets indésirables",
    "Les effets indésirables les plus fréquents sont gastro-intestinaux : nausées, diarrhée,",
    "vomissements. Cholélithiase fréquente. Pancréatite aiguë peu fréquente.",
    "5. PROPRIÉTÉS PHARMACOLOGIQUES",
    "Agoniste du récepteur du GLP-1.",
    "ANNEXE II",
    "B. CONDITIONS OU RESTRICTIONS DE DÉLIVRANCE",
    "NOTICE : INFORMATION DE L'UTILISATEUR",
    "4. Quels sont les effets indésirables éventuels ?",
]


def ema_pdf() -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    y = 800
    for line in EMA_LINES:
        c.drawString(40, y, line)
        y -= 18
    c.save()
    return buf.getvalue()
