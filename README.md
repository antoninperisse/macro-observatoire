# Observatoire macro

Chaque jour, l'application lit des données de marché et macroéconomiques publiques, publie un avis
court (haussier, neutre ou baissier par marché), l'enregistre, puis vérifie plus tard si elle
était juste.

**Simulation uniquement.** Aucun ordre, aucun courtier, aucune transaction : ces fonctions
n'existent pas dans le code. Les avis sont des hypothèses incertaines, pas des conseils financiers.

## Lancer

Double-clique sur `lancer.bat`. La page s'ouvre sur <http://127.0.0.1:8420>. Laisse la fenêtre noire
ouverte : la fermer arrête l'application et donc l'analyse quotidienne.

### Installation (déjà faite sur ce PC)

Il faut Python 3.11 ou plus récent. Dans PowerShell, depuis ce dossier :

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Garde le projet **hors de OneDrive** : la synchronisation peut verrouiller la base de données.

## Recevoir l'avis sur ton téléphone (Telegram)

1. Installe Telegram, cherche **@BotFather**, envoie `/newbot` et suis les questions. Il te donne un
   **jeton** du type `123456:ABC...`. Traite-le comme un mot de passe.
2. Ouvre la conversation avec ton nouveau bot et envoie-lui `/start`. Sans cela, il n'a pas le droit
   de t'écrire.
3. Copie `.env.example` en `.env` et colle le jeton :
   ```
   TELEGRAM_BOT_TOKEN=123456:ABC...
   ```
4. Récupère ton identifiant de conversation avec cette commande, depuis ce dossier :
   ```powershell
   $t = (Get-Content .env | Select-String '^TELEGRAM_BOT_TOKEN=').Line.Split('=',2)[1]; (Invoke-RestMethod "https://api.telegram.org/bot$t/getUpdates").result.message.chat.id
   ```
   Si rien ne s'affiche, renvoie un message au bot et recommence.
5. Ajoute le nombre obtenu dans `.env` : `TELEGRAM_CHAT_ID=...`
6. Relance l'application, puis **Configuration → Envoyer un message de test**.

Si tu as déjà créé un bot pour `trading-bot`, tu peux réutiliser ses valeurs
(`BOT_TELEGRAM_TOKEN` et `BOT_TELEGRAM_CHAT_ID`) sous les noms ci-dessus.

Le message part après l'analyse **planifiée**, pas après une analyse manuelle. En cas d'échec,
5 envois au maximum sont tentés, à 10 minutes d'intervalle. `.env` est exclu de git.

## Recevoir l'avis PC éteint (GitHub)

La tâche `.github/workflows/avis-quotidien.yml` fait tourner l'analyse chez GitHub, envoie le message
Telegram et range chaque avis dans `historique/`. Le PC ne sert plus qu'à consulter.

1. Publie ce dossier dans un dépôt GitHub **privé**.
2. Sur la page du dépôt : **Settings → Secrets and variables → Actions → New repository secret**.
   Crée `TELEGRAM_BOT_TOKEN`, puis `TELEGRAM_CHAT_ID`, avec les valeurs de ton fichier `.env`.
3. **Actions → Avis quotidien → Run workflow**, mode `test` : les sources sont essayées et tu reçois
   un message, sans rien enregistrer. Tous les marchés doivent afficher `OK`.
4. Seulement si le test réussit : dans l'application, **Configuration**, coche « L'analyse
   quotidienne tourne en ligne ». Le PC cesse alors d'analyser et de notifier tout seul, et récupère
   l'historique toutes les 30 minutes.

L'avis part après 8 h, heure de Paris. GitHub peut retarder ou sauter des passages : dix sont
prévus par jour, et un seul avis est publié. En cas d'échec, GitHub t'écrit par e-mail et la page **Actions** donne
la raison.

Les réglages en ligne sont dans `config-en-ligne.json`, séparés de ceux du PC. Pour une heure plus
tardive que 10 h, décale aussi les lignes `cron` de la tâche (heures UTC). Une analyse lancée à la main
sur le PC reste sur le PC.

Pour revenir au PC : décoche la case, puis désactive la tâche dans **Actions**.

## Régler

Dans l'écran **Configuration** : heure, fuseau horaire, horizon (1, 7, 14 ou 30 jours), marchés,
sources, notification, données réelles ou démonstration. Ces choix sont dans `data/settings.json`.

Dans `.env` : le jeton et l'identifiant Telegram, et `OBS_PORT` pour changer de port.

**Sans la mise en ligne ci-dessus, l'analyse quotidienne exige que le PC soit allumé et
l'application ouverte.** Si l'heure est
passée, l'analyse du jour est rattrapée à l'ouverture. Pour l'ouvrir avec Windows : `Win + R`,
`shell:startup`, puis place un raccourci vers `lancer.bat` dans ce dossier.

## Sources

| Source | Données | Remarque |
|---|---|---|
| Yahoo Finance | S&P 500, CAC 40, IEF, or, Brent, VIX | accès public **non officiel**, peut changer |
| BCE via Frankfurter | EUR/USD | taux de référence BCE |
| BCE | inflation zone euro, taux de dépôt | officiel, parfois lent ou indisponible |
| Trésor américain | taux 3 mois et 10 ans | officiel |
| BLS | inflation et chômage US | officiel, environ 25 requêtes par jour |
| CoinGecko | Bitcoin | débit limité |

Aucune clé n'est nécessaire. Une donnée absente ou périmée est signalée et n'est jamais remplacée.
Un marché sans cours récent n'a pas de prévision. Si aucun marché n'est exploitable, rien n'est
publié.

Le mode **démonstration** utilise des cours fictifs (base 100) et une base séparée, `data/demo.db`.
Il s'active à la main, ou seul si toutes les sources sont désactivées, jamais à cause d'une panne.

## Comment l'avis est formé

Des règles simples, lisibles dans `src/observatoire/model.py` :

- **technique (70 %)** : écart à la moyenne 50 séances, variation sur 20 séances, excès (RSI) ;
- **macro (30 %)** : volatilité, taux, inflation, chômage, avec un sens supposé par type de marché.

Le score va de −1 à +1. Au-delà de ±0,20, le scénario est haussier ou baissier ; sinon il est neutre.
La **confiance** mesure l'accord entre les signaux. Ce n'est pas une probabilité de réussite.

## Comment il est vérifié

- La **zone neutre** est fixée à la publication : une demi-volatilité attendue sur l'horizon.
- Le résultat est la première clôture publiée à l'échéance ou après, par la même source.
- Scénario exact si la variation tombe dans la zone annoncée. L'écart est la distance à cette
  zone.
- Sans clôture probante (panne, échéance trop ancienne, cours de référence révisé de plus de 2 %),
  l'hypothèse reste en attente.
- Le taux de scénarios exacts est comparé à la réponse « toujours neutre ».
- Relancer l'analyse sur les mêmes clôtures ajoute un avis à l'historique, mais ne compte pas deux
  fois.

L'historique est en ajout seul : la base refuse toute modification ou suppression.

## Take profit, stop loss et couleur du jour

Chaque prévision reçoit à la publication des niveaux **simulés**, enregistrés avec elle. Ils servent
à la noter : aucun ordre n'existe.

| Scénario | Gagnée si | Perdue si |
|---|---|---|
| Hausse, baisse | le take profit est atteint en premier | le stop loss est atteint en premier |
| Neutre | le cours reste dans le couloir jusqu'à l'échéance | il en sort |

- Take profit et stop loss sont à 1,5 fois la volatilité attendue sur l'horizon, le couloir neutre à
  ± 1 fois. Au hasard, ces largeurs donnent environ 50 % (hausse, baisse) et 55 % (neutre) de gains.
- Si aucun niveau n'est atteint à l'échéance, le sens du mouvement tranche.
- La comparaison se fait sur les **clôtures** : un niveau touché en séance seulement est ignoré.
- Sans donnée fiable, la prévision n'est pas jugée.
- Les avis du 23/12/2026, publiés avant cet ajout, utilisent la même formule sur la volatilité
  enregistrée ce jour-là ; l'interface le signale.

La page **Historique** colore chaque jour de publication : **vert** si la majorité des prévisions du
jour est gagnée (4 sur 7), **rouge** si la majorité est perdue, **gris** tant qu'aucune majorité
n'est acquise. Une couleur acquise ne change plus. Seule la première prévision de chaque marché
compte par jour. Le taux vaut gagnées / (gagnées + perdues).

La page **Vérification** pose une question plus stricte : le scénario exact s'est-il réalisé ?

Stockage : niveaux dans `predictions`, résultats dans `outcomes`, tous deux en ajout seul. Les
constantes sont dans `niveaux.py`.

## Consulter le suivi partout (site)

La tâche GitHub reconstruit après chaque passage un site en lecture seule avec les mêmes écrans
(`python -m observatoire.site _site` pour l'essayer). Pour l'activer :

1. Dans le dépôt : **Settings**, en bas de **General**, **Change visibility**, **Make public**.
   GitHub Pages est réservé aux dépôts publics avec un compte gratuit. Le code et les prévisions
   deviennent visibles par tous ; les Secrets Telegram restent cachés.
2. **Settings**, **Pages**, **Source** : **GitHub Actions**.
3. **Actions**, **Avis quotidien**, **Run workflow**, mode **analyse**.

Adresse : `https://<utilisateur>.github.io/macro-observatoire/`. Le lien est ensuite ajouté au
message Telegram. Le haut de page affiche la date de mise à jour et un avertissement au-delà de
36 heures.

## Limites

- Les règles n'ont pas été validées sur le passé. Rien ne dit qu'elles battent le hasard.
- Des avis quotidiens à 7 jours se chevauchent : les résultats ne sont pas indépendants.
- L'or et le Brent sont des contrats à terme : un changement d'échéance peut créer un faux
  mouvement. IEF est suivi hors dividendes.
- Pas de lecture de l'actualité ni du calendrier économique.

## Dépannage

| Symptôme | Solution |
|---|---|
| La page ne s'ouvre pas | Vérifie que la fenêtre de `lancer.bat` est ouverte. |
| « address already in use » | L'application tourne déjà, ou change `OBS_PORT` dans `.env`. |
| Une source est indisponible | **Configuration → Tester les sources**. Réessaie plus tard ou désactive-la. |
| « Jeton refusé » | Recopie `TELEGRAM_BOT_TOKEN` sans espace ni guillemet, puis relance. |
| « Conversation introuvable » | Envoie `/start` au bot et vérifie `TELEGRAM_CHAT_ID`. |
| Pas de message ce matin | PC éteint, application fermée ou notification désactivée. Le dernier envoi est affiché dans Configuration. |
| Hypothèse échue sans verdict | Clôture pas encore publiée. **Vérification → Vérifier les échéances**. |

Sauvegarde : copie le dossier `data`, application fermée.

## Développement

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\ruff.exe check .
```

```
src/observatoire/
├── catalog.py    marchés, indicateurs, sources
├── sources.py    données observées (réseau)
├── demo.py       données fictives
├── model.py      hypothèses (règles)
├── evaluate.py   résultats observés après coup
├── store.py      SQLite en ajout seul
├── service.py    enchaînement, planification, synchronisation
├── niveaux.py    take profit et stop loss simulés
├── suivi.py      calendrier et couleur du jour
├── site.py       version en ligne, en lecture seule
├── portable.py   historique en fichiers, fusionnable
├── cloud.py      analyse quotidienne sur GitHub
├── notify.py     Telegram
├── app.py        API locale (127.0.0.1)
└── web/          interface
```

Si tu changes les règles, incrémente `MODEL_VERSION` : chaque avis garde la version utilisée.
