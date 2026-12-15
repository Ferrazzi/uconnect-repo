"use strict";
const it = {
 Photos:"Foto", Library:"Raccolta", Timeline:"Cronologia", Albums:"Album", Favorites:"Preferiti",
 "Continue watching":"Continua a guardare", Categories:"Categorie", Settings:"Impostazioni", "Search library":"Cerca nella raccolta",
 "Scan files":"Scansiona i file", "Upload photos":"Carica foto", "Add category":"Aggiungi categoria", "Edit category":"Modifica categoria",
 "All videos":"Tutti i video", "Load more":"Carica altri", "No items here yet.":"Qui non ci sono ancora elementi.",
 "Upload photos or connect a folder in Umbrel.":"Carica foto o collega una cartella in Umbrel.",
 "Add a category and select a folder containing videos.":"Aggiungi una categoria e seleziona una cartella che contiene video.",
 "No matches found.":"Nessun risultato.", Folder:"Cartella", movies:"Film", series:"Serie TV", personal:"Video personali",
 Storage:"Archiviazione", "Choose folders in the app’s Folder access menu in Umbrel.":"Scegli le cartelle dal menu Accesso alle cartelle dell’app in Umbrel.",
 "Assign a folder to each source in Umbrel. Then choose a source and subfolder for each category here.":"Assegna una cartella a ogni origine in Umbrel. Poi scegli qui l’origine e la sottocartella di ogni categoria.",
 Appearance:"Aspetto", Language:"Lingua", Theme:"Tema", System:"Sistema", Light:"Chiaro", Dark:"Scuro", Save:"Salva",
 "Settings saved.":"Impostazioni salvate.", "Scan finished.":"Scansione completata.", "Some folders are unavailable.":"Alcune cartelle sono irraggiungibili.",
 Close:"Chiudi", Back:"Indietro", "Remove category":"Rimuovi categoria", "Remove this category? The files will stay in their folder.":"Rimuovere la categoria? I file rimarranno nella loro cartella.",
 Cancel:"Annulla", "Browse folders":"Sfoglia cartelle", Name:"Nome", Type:"Tipo", Movies:"Film", "TV shows":"Serie TV", "Personal videos":"Video personali",
 Source:"Origine", "Use this folder":"Usa questa cartella", Sort:"Ordina", "File name":"Nome file", "Recently modified":"Modificati di recente",
 "Download original":"Scarica originale", "Add to favorites":"Aggiungi ai preferiti", "Remove from favorites":"Rimuovi dai preferiti",
 Previous:"Precedente", Next:"Successiva", Play:"Riproduci", "The browser cannot play this format.":"Il browser non riesce a riprodurre questo formato.",
 "No description yet.":"Nessuna descrizione disponibile.", Cast:"Cast", Director:"Regia", Rating:"Valutazione",
 "Video metadata":"Metadati video", "Match metadata":"Abbina metadati", "Match category":"Abbina categoria", "Search TMDB":"Cerca su TMDB", Title:"Titolo", Year:"Anno",
 "TMDB API read access token":"Token di lettura API di TMDB", "A token is already saved":"Un token è già salvato",
 "Remove token":"Rimuovi token", "This product uses the TMDB API but is not endorsed or certified by TMDB.":"Questo prodotto usa l’API di TMDB e non è approvato né certificato da TMDB.",
 "Metadata updated.":"Metadati aggiornati.", "Matching titles…":"Abbinamento in corso…",
 "Destination album (optional)":"Album di destinazione (facoltativo)", "Choose files":"Scegli file", "Operation failed.":"Impossibile completare l’operazione.",
 "Uploaded photos":"Foto caricate", "Uploading photos":"Caricamento foto", "Matched videos":"Video abbinati",
 invalid_path:"Il nome o il percorso non è valido.", invalid_image:"Il file non è una foto supportata.",
 invalid_token:"Il token TMDB non è valido.", missing_token:"Aggiungi un token di lettura TMDB nelle Impostazioni.",
 folder_unavailable:"La cartella non è disponibile.", storage_unavailable:"L’archiviazione al momento non è disponibile.",
 metadata_unavailable:"TMDB non ha risposto correttamente. Controlla il token e la connessione del server.",
 file_too_large:"La foto supera 256 MiB.", workspace_changed:"La raccolta è cambiata. Ricarica e riprova."
};
const en = {
 movies:"Movies source", series:"TV series source", personal:"Personal videos source",
 invalid_path:"The folder or name is invalid.", invalid_image:"The file is not a supported photo.",
 invalid_token:"The TMDB token is invalid.", missing_token:"Add a TMDB read access token in Settings.",
 folder_unavailable:"This folder is unavailable.", storage_unavailable:"Storage is currently unavailable.",
 metadata_unavailable:"TMDB did not respond successfully. Check the token and server connection.",
 file_too_large:"This photo exceeds 256 MiB.", workspace_changed:"The library changed. Refresh and try again."
};

Object.assign(it, {
  Videos:"Video", Trash:"Cestino", Origins:"Origini", "Umbrel library":"Libreria Umbrel",
  "External disk":"Disco esterno", "Network folder":"Cartella di rete", Utilities:"Utility", Screenshots:"Screenshot",
  Panoramas:"Panorami", "360° photos":"Foto a 360°", Years:"Anni", Months:"Mesi", Days:"Giorni",
  "Thumbnail size":"Dimensione miniature", Small:"Piccole", Medium:"Medie", Large:"Grandi",
  "Move to trash":"Sposta nel cestino", Restore:"Ripristina", "Upload media":"Carica foto e video",
  "Uploaded files":"File caricati", "Uploading files":"Caricamento file",
  "Drop photos or videos here to upload.":"Trascina qui foto o video per caricarli.",
  "Trash hides items from the library and preserves the original files.":"Il cestino nasconde gli elementi dalla raccolta e conserva i file originali."
});

Object.assign(it, {"Live Photos":"Live Photos","Play motion":"Riproduci movimento","New album":"Nuovo album",
  "Add to album":"Aggiungi ad album","Remove from album":"Rimuovi dall’album","Choose album":"Scegli un album",
  "Added to album.":"Aggiunta all’album.","Create":"Crea",invalid_album:"Nome o album non valido."});
en.invalid_album="Invalid name or album.";

Object.assign(it,{"Your personal photo gallery":"La tua galleria personale","Movies, TV shows and personal videos":"Film, serie TV e video personali","Featured":"In evidenza","Details":"Dettagli","From your library":"Dalla tua libreria","Open photo":"Apri foto"});

Object.assign(it,{"Grid view":"Vista griglia","List view":"Vista elenco","Memories":"Ricordi","All photos":"Tutte le foto","remaining":"rimanenti"});

Object.assign(it,{file_too_large:"File troppo grande per il caricamento."});
en.file_too_large="File exceeds the upload limit.";

Object.assign(it,{"Series":"Serie TV","All series":"Tutte le serie","Season":"Stagione","Episodes":"Episodi",
 "episodes":"episodi","watched":"visti","Next episode":"Prossimo episodio","Genres":"Generi","Recently added":"Aggiunti di recente",
 "No series found.":"Nessuna serie trovata.","Match series":"Abbina serie","Series metadata updated.":"Metadati della serie aggiornati.",
 "episode":"episodio"});
Object.assign(en,{"episodes":"episodes","watched":"watched","episode":"episode"});
Object.assign(it,{"Media info":"Info media","Streaming error.":"Errore di streaming.","Continue watching":"Continua a guardare","Subtitles":"Sottotitoli",
 "Cache":"Cache","Thumbnail cache limit (MB, 0 = unlimited)":"Limite cache miniature (MB, 0 = illimitato)",
 "Thumbnails are cleaned after each scan when the limit is set.":"Le miniature vengono pulite dopo ogni scansione quando il limite è impostato.",
 "Scan log":"Log scansione","Show log":"Mostra log","No scan history.":"Nessuno storico scansioni.","Scanning…":"Scansione…",
 "Profiles":"Profili","Add profile":"Aggiungi profilo","Edit profile":"Modifica profilo","Profile saved.":"Profilo salvato.",
 "No profiles yet.":"Nessun profilo ancora.","Child":"Bambino","Child profile":"Profilo bambino",
 "Max rating":"Classificazione massima","Leave empty to keep":"Lascia vuoto per mantenere","PIN":"PIN","Color":"Colore"});
