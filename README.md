# UConnect Download per UmbrelOS

Questo repository è uno **store comunitario Umbrel**. Contiene l’app UConnect Download con interfaccia web e un’API usata dall’app Android UConnect. Il processo di download gira sul server.

## Installazione

1. In Umbrel apri **App Store → ⋯ → Store comunitari** e aggiungi `https://github.com/Ferrazzi/uconnect-repo`. Puoi usare anche **Applicazioni → Umbrel App Store → Aggiungi store comunitario** in UConnect con l’account proprietario.
2. Apri lo store **UConnect** e installa **UConnect Download**.
3. Nelle impostazioni dell’app, usa **Accesso cartelle** per selezionare la destinazione e la cartella temporanea dei torrent. Entrambe devono essere scrivibili dall’utente del servizio (UID/GID 1000). L’app dispone anche di cartelle predefinite. La porta 8765 deve essere disponibile.
4. Apri **UConnect Download** dal pannello Umbrel. Su Android 0.1.4 apri **Trasferimenti → Sul server**. Se la sessione Android precede il supporto al gateway delle app, accedi di nuovo a Umbrel.

Android e il pannello web mostrano la stessa coda, con avanzamento, velocità di download e upload e azioni **Pausa**, **Riprendi**, **Riprova**, **Annulla** e **Rimuovi dallo storico**. Rimuovere un torrent dalla coda conserva i file nella sua sottocartella `Torrent/<hash>`. Per i download HTTP, annullare una voce elimina il parziale e rimuovere una voce completata conserva il file scaricato. Un file HTTP che ha lo stesso nome di uno esistente viene salvato con un nuovo nome.

## Impostazioni

In **Impostazioni → Accesso** puoi attivare il login aggiuntivo e scegliere l’utente e la password di UConnect Download. Con l’opzione disattivata si entra con la sessione Umbrel, che deve restare attiva nelle impostazioni dell’app sul NAS. Il login aggiuntivo vale anche per Android. Se cambi utente o password, gli altri dispositivi devono accedere nuovamente.

In **Impostazioni → Trasferimenti**, usa **Sfoglia dischi** dalla destinazione che vuoi cambiare. Umbrel apre l’archiviazione di UConnect Download in una nuova scheda. In **Accesso cartelle**, scegli **Download destination** o **Temporary torrent folder**, quindi seleziona il disco interno, un disco USB o una condivisione di rete montata e salva. Su UConnect puoi anche digitare un percorso relativo o usare **Sfoglia sottocartelle** all’interno della cartella concessa. Lascia vuoto il campo per usare la cartella esatta scelta in Umbrel. Da Android 0.1.5 puoi scegliere i volumi direttamente nel selettore.

Il pannello web parte in inglese. In **Settings → Language** scegli **English** o **Italiano**. La lingua viene salvata sul server e vale anche per la schermata di accesso.

- **Destinazione e spazio temporaneo**. Le impostazioni del pannello permettono di indicare sottocartelle relative già esistenti nelle due cartelle concesse da Umbrel. In Android 0.1.3 o successivo, il proprietario può selezionare anche le cartelle principali. I nuovi torrent usano uno spazio temporaneo distinto per hash. Transmission sposta i file completati nella destinazione finale. Cambiare sottocartella vale per i prossimi trasferimenti.
- **Limiti torrent**. Puoi regolare banda in download e upload, download simultanei e rapporto di seeding. Usa 0 come limite di velocità per lasciare la banda libera. Un rapporto di 1 equivale a condividere la dimensione scaricata. Il seeding si ferma dopo 30 minuti di inattività.
- **File del download**. Il dettaglio mostra avanzamento e dimensione per file. Per un magnet, compare l’elenco quando Transmission riceve i metadati.

Se aggiorni dalla 0.2.0, lascia terminare i trasferimenti prima di cambiare le cartelle principali in Umbrel. Le nuove sottocartelle possono essere impostate dopo l’aggiornamento.

La 0.3.2 corregge l’avvio del pannello dopo l’aggiornamento. Installa la versione nuova sopra l’app esistente. Umbrel aggiorna i file del programma in `hooks`, mentre la coda, le impostazioni e i download restano nei volumi dell’app.

Il servizio accetta link HTTP(S) pubblici sulle porte standard, link che terminano in `.torrent`, file `.torrent` BitTorrent v1 fino a 2 MiB e magnet BTIH. Transmission gestisce i trasferimenti BitTorrent nel suo container e mantiene la coda dopo i riavvii. La ripresa di un file HTTP parziale dipende dal supporto del sito a richieste Range con un ETag forte. Cambiare destinazione può richiedere di riscaricare i parziali.

Il sorgente Android è nel [repository UConnect](https://github.com/Ferrazzi/uconnect).

Riferimento ufficiale: [Aggiungere uno store comunitario](https://umbrel.com/support/apps/how-to-add-a-community-app-store).
