"""Cliente de la API GraphQL de OpenContracts 3.1.1 usado por el Portal Unico."""
import base64
import os
import time

import httpx

OC_INTERNAL = os.environ.get("OC_INTERNAL", "http://localhost:8000").rstrip("/")
OC_PUBLIC = os.environ.get("OC_PUBLIC", "http://localhost:3000").rstrip("/")
OC_API_PUBLIC = os.environ.get("OC_API_PUBLIC", "http://localhost:8000").rstrip("/")
OC_USER = os.environ.get("OC_USER", "despacho")
OC_PASSWORD = os.environ.get("OC_PASSWORD", "Lucern2026!")

LABELSET = "Tipos de escrito"
ETIQUETAS = [
    ("Libelo", "#3b6ef0", "Escrito de demanda"),
    ("Auto", "#fcd34d", "Autos y providencias del tribunal"),
    ("Contestación", "#f43333", "Contestación de la demanda"),
    ("Pruebas", "#10b981", "Promoción y evacuación de pruebas"),
    ("Sentencia", "#111111", "Sentencias y borradores de sentencia"),
]


class OpenContractsError(Exception):
    pass


class OpenContracts:
    def __init__(self):
        self._token = None
        self._exp = 0
        self.http = httpx.Client(base_url=OC_INTERNAL, timeout=120)

    def token(self):
        if self._token and time.time() < self._exp:
            return self._token
        d = self._gql("mutation($u:String!,$p:String!){tokenAuth(username:$u,password:$p){token}}",
                      {"u": OC_USER, "p": OC_PASSWORD}, auth=False)
        self._token = d["tokenAuth"]["token"]
        self._exp = time.time() + 6 * 24 * 3600
        return self._token

    def _gql(self, query, variables=None, auth=True, intentos=4):
        for intento in range(intentos):
            headers = {"Authorization": "Bearer " + self.token()} if auth else {}
            r = self.http.post("/graphql/", json={"query": query, "variables": variables or {}}, headers=headers)
            if r.status_code >= 400:
                raise OpenContractsError(f"HTTP {r.status_code}: {r.text[:300]}")
            data = r.json()
            if data.get("errors"):
                msg = "; ".join(e.get("message", "") for e in data["errors"])
                # OpenContracts limita las escrituras por minuto: esperar y reintentar
                if "Limit exceeded" in msg and intento < intentos - 1:
                    time.sleep(15)
                    continue
                raise OpenContractsError(msg)
            return data["data"]

    def salud(self):
        try:
            r = self.http.get("/admin/login/", timeout=5)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    # -------- configuracion: label set "Tipos de escrito" --------
    def asegurar_labelset(self):
        d = self._gql("query($t:String){labelsets(title:$t){edges{node{id title allAnnotationLabels{id text}}}}}",
                      {"t": LABELSET})
        nodos = [e["node"] for e in d["labelsets"]["edges"]]
        if nodos:
            ls = nodos[0]
        else:
            ls = self._gql("mutation($t:String!,$d:String){createLabelset(title:$t,description:$d){ok message obj{id}}}",
                           {"t": LABELSET, "d": "Clasificación de los escritos del expediente (sustituye las pestañas físicas)."}
                           )["createLabelset"]["obj"]
            ls["allAnnotationLabels"] = []
        existentes = {l["text"]: l["id"] for l in ls.get("allAnnotationLabels") or []}
        for texto, color, desc in ETIQUETAS:
            if texto not in existentes:
                r = self._gql("""mutation($ls:String!,$t:String,$c:String,$d:String){
                    createAnnotationLabelForLabelset(labelsetId:$ls,text:$t,color:$c,description:$d,
                    labelType:"DOC_TYPE_LABEL",icon:"file"){ok objId}}""",
                              {"ls": ls["id"], "t": texto, "c": color, "d": desc})
                existentes[texto] = r["createAnnotationLabelForLabelset"]["objId"]
        return ls["id"], existentes

    # -------- corpus por expediente --------
    def crear_corpus(self, titulo, descripcion, labelset_id):
        r = self._gql("""mutation($t:String,$d:String,$ls:String){createCorpus(title:$t,description:$d,labelSet:$ls)
                          {ok message objId}}""", {"t": titulo, "d": descripcion, "ls": labelset_id})["createCorpus"]
        if not r["ok"]:
            raise OpenContractsError(r["message"])
        return r["objId"]

    def corpus(self, corpus_id):
        return self._gql("""query($id:ID!){corpus(id:$id){id title slug creator{slug}
            documents{edges{node{id title slug description created pageCount backendLock processingFinished}}}}}""",
                         {"id": corpus_id})["corpus"]

    def buscar_corpus(self, titulo):
        d = self._gql("query($t:String){corpuses(title_Contains:$t){edges{node{id title slug creator{slug}}}}}",
                      {"t": titulo})
        return [e["node"] for e in d["corpuses"]["edges"]]

    def subir_documento(self, corpus_id, nombre_archivo, contenido: bytes, titulo, descripcion):
        r = self._gql("""mutation($f:String!,$n:String!,$t:String!,$d:String!,$c:ID){
            uploadDocument(base64FileString:$f,filename:$n,title:$t,description:$d,makePublic:false,addToCorpusId:$c)
            {ok message document{id slug}}}""",
                      {"f": base64.b64encode(contenido).decode(), "n": nombre_archivo, "t": titulo,
                       "d": descripcion, "c": corpus_id})["uploadDocument"]
        if not r["ok"]:
            raise OpenContractsError(r["message"])
        return r["document"]

    def etiquetar_tipo(self, corpus_id, documento_id, etiqueta_id):
        return self._gql("""mutation($l:String!,$c:String!,$d:String!){
            addDocTypeAnnotation(annotationLabelId:$l,corpusId:$c,documentId:$d){ok}}""",
                         {"l": etiqueta_id, "c": corpus_id, "d": documento_id})

    # -------- IA: conversaciones del corpus y respuestas con fuentes --------
    def conversaciones(self, corpus_id):
        d = self._gql("""query($c:String){conversations(corpusId:$c,first:50){edges{node{id title createdAt conversationType}}}}""",
                      {"c": corpus_id})
        return [e["node"] for e in d["conversations"]["edges"]]

    def mensajes(self, conversacion_id):
        return self._gql("""query($c:ID!){chatMessages(conversationId:$c){id msgType content data createdAt}}""",
                         {"c": conversacion_id})["chatMessages"]

    def crear_hilo(self, corpus_id, titulo, mensaje, documento_id=None):
        r = self._gql("""mutation($c:String,$d:String,$t:String!,$m:String!){
            createThread(corpusId:$c,documentId:$d,title:$t,initialMessage:$m){ok message obj{id}}}""",
                      {"c": corpus_id, "d": documento_id, "t": titulo, "m": mensaje})["createThread"]
        if not r["ok"]:
            raise OpenContractsError(r["message"])
        return r["obj"]["id"]

    # -------- IA: extraccion estructurada (Extracts) --------
    def crear_extraccion(self, corpus_id, nombre, columnas, documento_ids, iniciar=False):
        """Prepara un Extract de OpenContracts: fieldset con una columna por dato clave,
        extract sobre el corpus y documentos agregados. Ejecutarlo (iniciar=True) requiere
        la clave del modelo de lenguaje configurada en OpenContracts."""
        fs = self._gql("""mutation($n:String!,$d:String!){createFieldset(name:$n,description:$d){ok message obj{id}}}""",
                       {"n": nombre, "d": "Datos clave del expediente extraídos por la IA de OpenContracts"})["createFieldset"]
        if not fs["ok"]:
            raise OpenContractsError(fs["message"])
        fs_id = fs["obj"]["id"]
        for col, pregunta in columnas:
            r = self._gql("""mutation($f:ID!,$n:String!,$q:String!,$i:String!){createColumn(fieldsetId:$f,name:$n,query:$q,
                instructions:$i,outputType:"str",extractIsList:false){ok message}}""",
                          {"f": fs_id, "n": col, "q": pregunta, "i": pregunta})["createColumn"]
            if not r["ok"]:
                raise OpenContractsError(r["message"])
        ex = self._gql("""mutation($c:ID,$f:ID,$n:String!){createExtract(corpusId:$c,fieldsetId:$f,name:$n){ok msg obj{id}}}""",
                       {"c": corpus_id, "f": fs_id, "n": nombre})["createExtract"]
        if not ex["ok"]:
            raise OpenContractsError(ex["msg"])
        ex_id = ex["obj"]["id"]
        if documento_ids:
            self._gql("""mutation($d:[ID]!,$e:ID!){addDocsToExtract(documentIds:$d,extractId:$e){ok message}}""",
                      {"d": documento_ids, "e": ex_id})
        if iniciar:
            self._gql("""mutation($e:ID!){startExtract(extractId:$e){ok message}}""", {"e": ex_id})
        return ex_id

    def extracciones(self, corpus_id):
        d = self._gql("""query($c:ID){extracts(corpus:$c){edges{node{id name started finished}}}}""", {"c": corpus_id})
        return [e["node"] for e in d["extracts"]["edges"]]

    @staticmethod
    def url_extraccion(extract_id):
        return f"{OC_PUBLIC}/extracts/{extract_id}"

    # -------- enlaces publicos --------
    @staticmethod
    def url_corpus(creador_slug, corpus_slug):
        return f"{OC_PUBLIC}/c/{creador_slug}/{corpus_slug}"

    @staticmethod
    def url_documento(creador_slug, corpus_slug, doc_slug):
        return f"{OC_PUBLIC}/d/{creador_slug}/{corpus_slug}/{doc_slug}"
