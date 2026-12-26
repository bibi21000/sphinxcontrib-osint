Plugins
=======

.. osint:country:: FR
   :label: France

.. osint:country:: DE
   :label: Allemagne

.. osint:org:: acme
   :label: ACME
   :cats: alpha
   :country: FR

.. osint:ident:: alice
   :label: Alice
   :orgs: acme
   :cats: alpha
   :country: FR

.. osint:ident:: bob
   :label: Bob
   :orgs: acme
   :cats: alpha
   :country: FR

.. osint:ident:: carol
   :label: Carol
   :cats: beta
   :country: DE

.. osint:event:: ev1
   :label: Reunion
   :cats: alpha
   :country: FR
   :begin: 2024-01-01
   :from: alice
   :from-label: participe

.. osint:event:: ev2
   :label: Signature
   :cats: alpha
   :country: FR
   :begin: 2024-03-15
   :from: bob
   :from-label: participe

.. osint:carto:: monde
   :caption: Carte des pays
   :data-countries: FR:100:blue, DE:50

.. osint:carto:: personnes
   :caption: Carte des personnes
   :description: Répartition des personnes
   :data-object: idents

.. osint:timeline:: chrono
   :caption: Chronologie
   :description: Les évènements
