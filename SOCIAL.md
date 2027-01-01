# Plugins X, Facebook, Threads et Telegram

## Installation

    pip install -e ".[social]"

## conf.py

Activer seulement les réseaux utiles. Lire les secrets dans l'environnement.

    import os
    osint_x_enabled = True
    osint_x_bearer_token = os.getenv('X_BEARER_TOKEN')     # lecture
    osint_x_api_key = os.getenv('X_API_KEY')               # publication (OAuth 1.0a)
    osint_x_api_secret = os.getenv('X_API_SECRET')
    osint_x_access_token = os.getenv('X_ACCESS_TOKEN')
    osint_x_access_secret = os.getenv('X_ACCESS_SECRET')
    osint_x_max_posts = 100        # chaque message lu est facturé par X
    osint_x_max_followers = 0      # 0 : ni abonnés ni abonnements

    osint_facebook_enabled = True
    osint_facebook_token = os.getenv('FB_PAGE_TOKEN')
    osint_facebook_page = 'id_de_ma_page'                  # publication

    osint_threads_enabled = True
    osint_threads_token = os.getenv('THREADS_TOKEN')

    osint_telegram_enabled = True                          # lecture sans compte
    osint_telegram_bot_token = os.getenv('TG_BOT_TOKEN')   # publication
    osint_telegram_channel = 'mon_canal'

Chaque réseau accepte aussi `store`, `cache`, `max_posts`, `swearwords`,
`top_words`, `toxicity_model`, `toxicity_threshold`,
`suspicious_cluster_size` et `suspicious_cluster_ratio`.

## Directives

Remplacer `x` par `facebook`, `threads` ou `telegram`.

    .. osint:xpost:: annonce
       :label: Une annonce
       :url: https://x.com/compte/status/123
       :source:

    .. osint:xprofile:: cible
       :label: Compte suivi
       :account: compte

    .. osint:xstory:: fil1
       :pager:

       Premier message #osint

    .. osint:xstory:: fil2
       :parent: fil1

       Réponse au premier

## Commandes

    osint_x profile compte
    osint_x analyse-account compte
    osint_x story fil1               # essai à blanc
    osint_x story fil1 --no-dryrun   # publication réelle
    osint_x story-stats fil1

## Limites par réseau

| | X | Facebook | Threads | Telegram |
|---|---|---|---|---|
| Comptes lisibles | publics | Pages seulement | publics, 100+ abonnés | canaux publics avec aperçu web |
| Liste des abonnés | oui (payante) | non | non | non |
| Réponses collectées | oui | non | non | oui (celles du canal) |
| Images en publication | fichiers | fichiers ou URL | URL publiques | fichiers ou URL |
| Suite d'un récit | réponse | commentaire | réponse | réponse |

- Facebook : lire une Page que vous ne gérez pas exige l'accès « Page Public Content Access ».
- Threads : lire les comptes d'autrui exige la permission `threads_profile_discovery`.
- Les liens ne sont raccourcis que si le récit porte `:shortener: yes`.
