# LocalMarket API

API de la marketplace **LocalMarket**, qui met en relation les producteurs locaux du Burkina Faso et leurs clients. Stack : **FastAPI**, **PostgreSQL** et **Redis**, organisés en **monolithe modulaire**.

- Documentation interactive : `http://localhost:8000/api/v1/docs`
- Toutes les routes sont versionnées sous `/api/v1`.

## Démarrage rapide

### Avec Docker (recommandé)

Cette commande lance l'API, PostgreSQL et Redis :

```bash
docker compose up --build
```

Au premier démarrage, l'API joue les migrations puis charge les données de démonstration.

Comptes de démo (mot de passe `Password123!`) :

| Rôle | E-mail |
|---|---|
| Admin | `admin@localmarket.bf` |
| Vendeur | `user5@localmarket.bf` (boutique « Coopérative Wend Panga »), `user6@…`, `user10@…` |
| Client | `user2@localmarket.bf`, `user3@localmarket.bf`, `user4@localmarket.bf` |

Pour la stack complète avec le front, voir le README de `LocalMarket-front`.

### En local, sans Docker

Prérequis : Python 3.12 ou plus et un PostgreSQL accessible.

```bash
python -m venv .venv && .venv/Scripts/activate      # Windows (sous Linux : source .venv/bin/activate)
pip install -r requirements-dev.txt
cp .env.example .env                                 # puis adapter DATABASE_URL
alembic upgrade head
python -m scripts.seed                               # données de démo (facultatif) ; images générées dans le stockage media, aucune ressource externe
uvicorn app.main:app --reload
```

## Tests et qualité

```bash
pytest                                                          # SQLite temporaire, aucun service requis
TEST_DATABASE_URL=postgresql+asyncpg://…/localmarket_test pytest # contre PostgreSQL
ruff check . && ruff format --check .
```

La suite couvre :

- l'authentification et les rôles ;
- l'isolation des données (IDOR) ;
- le prix calculé côté serveur et la réservation de stock ;
- la machine à états des commandes ;
- les parcours Orange Money (OTP), Wave, webhook signé et paiement à la livraison ;
- les avis vérifiés, le cache, les tableaux de bord ;
- les **règles d'architecture** : aucun import ni clé étrangère entre modules (`tests/test_architecture.py`).

## Architecture

```
app/
├── core/                 # transverse, sans logique métier
│   ├── config.py         # paramètres (variables d'environnement)
│   ├── database.py       # moteur async SQLAlchemy, Base, conventions de nommage
│   ├── auth.py           # Principal (identité décodée du JWT), require_roles
│   ├── security.py       # Argon2id, JWT access/refresh
│   ├── cache.py          # Redis ou mémoire, invalidation par namespace versionné
│   ├── events.py         # bus d'événements de domaine
│   ├── logging.py        # logs structurés (structlog) + X-Request-ID
│   ├── exceptions.py     # erreurs métier → {code, message, details, requestId}
│   └── schemas.py        # CamelModel, pagination Page[T]
└── modules/
    ├── users/            # comptes, authentification, adresses
    ├── vendors/          # boutiques, candidature, modération
    ├── geo/              # régions, frais de livraison
    ├── catalog/          # catégories, produits, stock
    ├── reviews/          # avis, notes agrégées
    ├── cart/             # panier et favoris
    ├── orders/           # commandes, machine à états, frais de port
    ├── payments/         # Orange Money, Moov Money, Wave, paiement à la livraison
    ├── notifications/    # in-app + canaux e-mail/SMS
    ├── analytics/        # tableaux de bord (lecture seule)
    └── registry.py       # assemblage : routeurs, abonnés, modèles
```

Chaque module contient `models.py`, `schemas.py`, `service.py` et `router.py`, plus deux fichiers publics :

- **`api.py`** : la façade que les autres modules ont le droit d'appeler. Elle renvoie des DTO immuables, jamais des modèles ORM.
- **`events.py`** : les événements que le module publie (son contrat asynchrone).
- `handlers.py`, le cas échéant, contient ses réactions aux événements des autres modules.

### Règles de découplage

Ces règles sont vérifiées par les tests.

1. On n'importe d'un autre module que `api` ou `events`.
2. Il n'y a **pas de clé étrangère SQL entre modules**, seulement des identifiants indexés. Certaines données sont dupliquées volontairement, par exemple `products.vendor_active`, que le module vendors met à jour par événement.
3. Les effets de bord inter-modules passent par des événements, publiés **après commit**. Par exemple, `payments.payment_succeeded` déclenche :
   - `orders`, qui marque la commande payée et la confirme ;
   - `notifications`, qui prévient le client.

   Le module payments ne connaît ni l'un ni l'autre.

### Extraire un module en microservice

1. Réimplémenter son `api.py` comme client HTTP ou gRPC vers le nouveau service.
2. Remplacer `bus.publish` par l'envoi vers un broker (RabbitMQ, Kafka, Redis Streams), idéalement via une table *outbox*.
3. Déplacer ses tables vers leur propre base. C'est possible sans migration croisée, puisqu'aucune clé étrangère ne sort du module.

### Transverse

- **Pagination :** `?page=1&size=20` (100 au maximum) → `{items, total, page, size, pages}`.
- **Cache :**
  - régions : 1 h ;
  - catégories : 10 min ;
  - recherches produits anonymes : 60 s ;
  - statistiques : 2 à 15 min.

  Le cache est invalidé à chaque écriture du module concerné.
- **Erreurs :** format unique `{code, message, details, requestId}`. `code` est stable (`stock_error`, `invalid_transition`, `email_taken`…) et le front peut s'y appuyer.
- **Logs :** JSON en production. Chaque requête est journalisée avec `request_id`, méthode, chemin, statut et durée, et l'identifiant est renvoyé dans l'en-tête `X-Request-ID`.
- **Recherche :** index trigrammes `pg_trgm` (migration `0002`) sur les noms et descriptions.

## Observabilité

- **Logs** : format JSON structuré, avec `request_id` dans chaque ligne et dans l'en-tête `X-Request-ID`.
- **Métriques Prometheus** sur `GET /metrics`. Nginx ne relaie pas cette route : elle se scrape depuis le réseau interne.
  - `lm_http_requests_total{method,route,status}` : nombre de requêtes ;
  - `lm_http_request_duration_seconds` : durée des requêtes ;
  - `lm_domain_events_total` : événements de domaine publiés ;
  - `lm_event_handler_failures_total` : échecs des abonnés aux événements.
- **Santé** : `GET /health` indique l'état de la base et l'uptime. Docker l'utilise comme healthcheck.

## Paiements mobile money

Chaque opérateur est un adaptateur indépendant (`app/modules/payments/providers/`) qui respecte le même contrat (`base.py`). Le service de paiement ne connaît que ce contrat.

| Moyen | Flux réel | Adaptateur |
|---|---|---|
| Orange Money BF | Le client compose `*144*4*6*montant#`, reçoit un OTP et le saisit. L'API marchande répond immédiatement. | `orange.py` : XML OMPREQ. Les balises sont à valider avec la documentation remise au contrat. |
| Moov Money | Demande « push » vers le téléphone, validation par code secret, puis consultation du statut. | `moov.py` : contrat REST générique. Chemins et champs sont en constantes à aligner sur la documentation Moov. |
| Wave | Session Checkout, puis redirection vers l'application Wave, puis webhook signé `Wave-Signature`. | `wave.py` : conforme à l'API Checkout publique. |
| Paiement à la livraison | Espèces remises au livreur LocalMarket, colis par colis (`cashDue` sur chaque sous-commande). Encaissement tracé au passage du colis à `delivered` ; paiement de la commande soldé quand tout est livré. | `sandbox.py` |
| Carte | Désactivée (prévue). | — |

**Modes de fonctionnement**

- `PAYMENT_MODE=sandbox` (par défaut) simule les opérateurs :
  - l'OTP valide est `123456` ;
  - un numéro qui se termine par `0000` simule un solde insuffisant ;
  - Wave renvoie un `redirectUrl` vers une caisse simulée servie par l'API (`GET /api/v1/payments/sandbox/wave/{reference}`, boutons « Payer » / « Annuler »), qui redirige ensuite vers `FRONTEND_URL/orders/{orderId}?payment=success|error` (selon le statut réel du paiement), comme le vrai Checkout. Elle accepte aussi les webhooks au format Wave natif. `API_PUBLIC_URL` doit pointer vers l'API.
- ⚠️ **Jamais `PAYMENT_MODE=sandbox` sur une instance accessible au public** : la caisse Wave simulée n'a pas d'authentification, toute personne connaissant une référence de paiement pourrait le marquer payé.
- `PAYMENT_MODE=live` active un opérateur seulement si **tous** ses identifiants sont renseignés (voir `.env.example`). Sinon, il apparaît « indisponible » dans le front.

**Webhooks**

- Route : `POST /api/v1/payments/webhooks/{provider}`.
- Wave utilise sa signature native. Les autres opérateurs utilisent un HMAC-SHA256 dans `X-Signature` (`PAYMENT_WEBHOOK_SECRET`).
- Le traitement est idempotent.

**Argent et reversements**

La plateforme encaisse tout (Wave, Orange Money, Moov, espèces remises au livreur LocalMarket) et reverse ensuite à chaque boutique sa part, commission déduite. Elle ne reverse que l'argent qu'elle a réellement reçu :

- paiement électronique : le colis est reversable une fois livré ;
- espèces : une fois livré **et** les espèces rendues par le livreur. L'admin enregistre la remise de caisse : `GET /api/v1/orders/cash-remittances/pending` liste les colis à remettre, `POST /api/v1/orders/cash-remittances` `{ "vendorOrderIds": [...] }` les marque remis.

Les frais de livraison d'une commande en espèces sont encaissés avec le premier colis remis au client.

**Réconciliation**

- Les paiements restés en attente sont réinterrogés auprès de l'opérateur, puis expirés après `PAYMENT_PENDING_TIMEOUT_MINUTES`.
- Elle tourne en boucle dans l'API (`PAYMENT_RECONCILE_INTERVAL_SECONDS`), ou par cron avec `python -m scripts.reconcile_payments`.

**Mise en production d'un opérateur**

1. Renseigner ses identifiants de test.
2. Lancer `pytest tests/test_payment_providers.py`. Ces tests utilisent des API simulées : adaptez les fixtures au format réel si la documentation de l'opérateur diffère.
3. Faire un paiement réel de faible montant, puis passer en `live`.

## Images

Route : `POST /api/v1/media/images` (multipart, champs `file` et `purpose` : product, logo, banner ou avatar). À chaque envoi, l'image est :

- décodée et vérifiée : les fichiers piégés et les formats autres que JPEG, PNG et WebP sont rejetés ;
- débarrassée de ses métadonnées EXIF, dont la position GPS ;
- remise dans le bon sens ;
- réduite à 1 600 px maximum et convertie en WebP ;
- accompagnée d'une miniature de 400 px.

Le stockage se configure avec `MEDIA_STORAGE` :

- `local` : un volume Docker servi sous `/media` ;
- `s3` : tout service compatible S3 (AWS, Cloudflare R2, MinIO…), éventuellement derrière un CDN (`S3_PUBLIC_BASE_URL`).

## Sécurité

- **Sessions** : refresh tokens persistés et renouvelés à chaque usage. Si un jeton déjà révoqué est réutilisé, toute la session est fermée.
- **Déconnexion** : `POST /auth/logout` pour la session courante, `POST /auth/logout-all` pour tous les appareils.
- **Mot de passe** : le changer ferme les autres sessions. La réinitialisation passe par un lien à usage unique valable 30 minutes. Hors production, le lien apparaît dans les logs (`email.sent`).
- **Limitation de débit par IP** (Redis) sur :
  - connexion : 10 / 5 min ;
  - inscription : 5 / h ;
  - réinitialisation du mot de passe ;
  - initiation de paiement : 10 / 10 min ;
  - **confirmation OTP : 5 / 10 min**, contre la force brute.

  Le dépassement renvoie une réponse 429 avec l'en-tête `Retry-After`.

## Commandes, sous-commandes et reversements

Une commande client est découpée en **une sous-commande par boutique** (`vendor_orders`). Chaque vendeur prépare, expédie et livre sa part à son rythme.

```
sous-commande : pending → confirmed → processing → shipped → delivered → refunded
                   └──────────┴────────────┴──→ cancelled  (stock de cette boutique restitué)
commande client = avancement de la sous-commande active la plus en retard
                  (annulée si toutes ses parts le sont)
```

**Calculs côté serveur**

- Prix, frais de port, total et numéro sont calculés par le serveur. Le stock est réservé avec `SELECT … FOR UPDATE`.
- La **commission de la plateforme** (`MARKETPLACE_COMMISSION_RATE`, 8 % par défaut) et le montant à reverser sont figés dans chaque sous-commande au moment de l'achat.

**Droits**

- **Vendeur** : `PATCH /orders/{id}/status` fait avancer *sa* sous-commande uniquement. Il peut l'annuler (rupture de stock, par exemple) tant qu'elle n'est pas expédiée. Si le client avait déjà payé, le montant passe dans `refundDue` et l'admin est alerté.
- **Client** : peut annuler tant que la commande est `pending` ou `confirmed`. Toutes les parts sont alors annulées.
- **Admin** : un changement de statut s'applique à toutes les sous-commandes qui le permettent. Il est aussi le seul à pouvoir rembourser.

**Notifications** : dans une commande multi-boutiques, le client est prévenu colis par colis (expédié, livré, annulé).

**Reversements**

- Une sous-commande devient **reversable** quand elle est livrée **et** que la commande est payée. En cas de paiement à la livraison, c'est le cas à la remise du dernier colis.
- `GET /orders/vendor/earnings` donne au vendeur son solde : en cours, disponible, déjà reversé.
- `GET /orders/payouts/due` liste à l'admin les boutiques qui ont un solde disponible.
- `POST /orders/payouts` (admin) crée le reversement. Il regroupe les sous-commandes disponibles et les marque comme payées, ce qui empêche de reverser deux fois la même vente.
- Le virement mobile money lui-même est effectué par la finance.

## Principaux endpoints

| Domaine | Routes |
|---|---|
| Auth | `POST /auth/register` · `/login` · `/refresh` · `/forgot-password` · `/change-password` · `GET /auth/me` |
| Utilisateurs | `PATCH /users/me` · `/users/me/addresses` (CRUD) · admin : `GET/PATCH/DELETE /users[/{id}]` |
| Vendeurs | `GET /vendors` · `/vendors/{id}` · `/vendors/me` · `POST /vendors` · `PATCH /vendors/{id}` · admin : `/approve` `/reject` `/suspend` `/reactivate` |
| Catalogue | `GET /categories` · `GET /products` (q, category, minPrice, maxPrice, vendorId, regionId, featured, inStock, sort…) · `/products/{id}` · `/products/mine` · `POST/PATCH/DELETE /products` |
| Avis | `GET/POST /products/{id}/reviews` · `GET /reviews/me` · `POST /reviews/{id}/helpful` |
| Panier | `GET /cart` · `POST /cart/items` · `PATCH/DELETE /cart/items/{id}` · `POST /cart/merge` · `GET/POST/DELETE /wishlist` |
| Commandes | `POST /orders` · `GET /orders` · `GET /orders/vendor` · `GET /orders/{id}` · `PATCH /orders/{id}/status` · `POST /orders/{id}/cancel` · `POST /orders/shipping-quote` |
| Reversements | `GET /orders/vendor/earnings` · `GET /orders/payouts` · admin : `GET /orders/payouts/due` · `POST /orders/payouts` |
| Paiements | `GET /payments/methods` · `POST /payments` · `POST /payments/{id}/confirm` · `GET /payments/order/{orderId}` |
| Notifications | `GET /notifications` · `/unread-count` · `POST /{id}/read` · `/read-all` |
| Statistiques | `/stats/public` · `/stats/admin` · `/stats/vendor` · `/stats/regions[/{id}]` |
| Santé | `GET /health` |

## Feuille de route technique

- **Uploads d'images :** stockage S3 ou Cloudinary avec URL signées. Les produits stockent aujourd'hui des URL.
- **Notifications :** file de tâches (arq ou Celery) et vrais fournisseurs e-mail/SMS.
- **Événements :** outbox transactionnelle pour garantir leur livraison.
- **Sécurité :** rate limiting (connexion, paiement) et révocation des refresh tokens.
- **Reversements :** virement automatique via l'API de décaissement d'un opérateur mobile money, et facturation de la commission.
- **International :** devises et pays supplémentaires (`regions.country` est déjà prévu).
