Titre
=====

.. osint:country:: FR
   :label: France
   :source:
   :url: https://example.org/fr
   :ident: republique

.. osint:city:: paris
   :label: Paris
   :country: FR
   :source:
   :url: https://example.org/paris
   :ident: mairie

.. osint:org:: acme
   :label: ACME
   :cats: alpha
   :country: FR
   :source:
   :url: https://example.org/acme

.. osint:ident:: alice
   :label: Alice
   :orgs: acme
   :cats: alpha
   :country: FR
   :city: paris
   :source:
   :url: https://example.org/alice
   :to: bob
   :to-label: connait
   :to-begin: 2020-01-01
   :to-end: 2021-01-01

.. osint:ident:: bob
   :label: Bob
   :orgs: acme
   :cats: beta

.. osint:ident:: carol
   :label: Carol
   :cats: beta
   :from: alice
   :from-label: aide
   :from-begin: 2020-01-01
   :from-end: 2021-01-01

.. osint:source:: s1
   :label: Source un
   :youtube: https://youtube.com/watch?v=x
   :cats: alpha

.. osint:relation::
   :label: emploie
   :from: bob
   :to: carol
   :cats: alpha
   :source:
   :url: https://example.org/rel

.. osint:event:: ev1
   :label: Reunion
   :cats: alpha
   :begin: 2024-01-01
   :end: 2024-01-02
   :source:
   :sources: s1
   :url: https://example.org/ev
   :from: alice
   :from-label: participe

.. osint:link::
   :label: present
   :from: bob
   :to: ev1
   :cats: alpha

.. osint:quote::
   :label: dit
   :from: ev1
   :to: ev1
   :cats: alpha

.. osint:report:: r1
   :caption: Rapport

.. osint:graph:: g1
   :caption: Graphe

.. osint:sourcelist:: sl1
   :caption: Sources

.. osint:eventlist:: el1
   :caption: Evenements
   :with-id: yes
   :with-url: yes

.. osint:identlist:: il1
   :caption: Personnes
   :with-id: yes
   :with-url: yes

.. osint:csv:: c1
   :caption: Export

Refs :osint:ref:`ident.alice` :osint:ref:`Lien <org.acme>` :osint:extsrc:`ident.alice`
:osint:extsrc:`Texte <event.ev1>` :osint:exturl:`ident.alice`
