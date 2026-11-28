import base64,gzip,os,tempfile,sqlite3,json,ssl
from pathlib import Path
from flask import Flask,request,render_template_string,send_file
from cryptography.hazmat.primitives.serialization import pkcs12,Encoding,PrivateFormat,NoEncryption
from lxml import etree
from signxml import XMLSigner,methods
import requests
app=Flask(__name__)
BASE='https://sefin.producaorestrita.nfse.gov.br/API/SefinNacional'
NS='http://www.sped.fazenda.gov.br/nfse'
PAGE='''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>CT Price | NFS-e</title><style>body{font:16px system-ui;background:#eef3f0;color:#19382d;margin:0}header{background:#164b38;color:white;padding:24px}main{max-width:850px;margin:30px auto;padding:16px}section{background:white;padding:24px;border-radius:14px}label{display:block;margin:16px 0 5px}input,textarea,button{box-sizing:border-box;width:100%;padding:12px;border:1px solid #b5c7bd;border-radius:7px}button{background:#164b38;color:white;margin-top:18px;cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere}small{color:#52665b}</style><header><strong>CT PRICE</strong> | Emissor Nacional NFS-e</header><main><section><h2>Transmissão de DPS — homologação</h2><p>Ambiente de testes. Não gera documento fiscal válido. Utilize uma DPS XML conforme o leiaute oficial vigente.</p><form method="post" enctype="multipart/form-data"><label>Certificado A1 (.pfx ou .p12)</label><input type="file" name="cert" accept=".pfx,.p12" required><label>Senha do certificado</label><input type="password" name="password" required autocomplete="off"><label>Arquivo DPS XML sem assinatura</label><input type="file" name="xml" accept=".xml" required><label><input style="width:auto" type="checkbox" required> Confirmo a transmissão em ambiente de testes.</label><button>Assinar e transmitir DPS</button></form><small>Certificado e senha não são gravados permanentemente. Execute somente em computador confiável.</small>{% if result %}<h3>Retorno da operação</h3><pre>{{result}}</pre>{% endif %}</section></main></html>'''
@app.route('/',methods=['GET','POST'])
def index():
    result=None
    if request.method=='POST':
        try:
            raw=request.files['xml'].read(2_000_001)
            if len(raw)>2_000_000: raise ValueError('XML excede limite')
            root=etree.fromstring(raw,etree.XMLParser(resolve_entities=False,no_network=True,load_dtd=False))
            if root.tag!=f'{{{NS}}}DPS': raise ValueError('Arquivo não é DPS nacional')
            inf=root.find(f'{{{NS}}}infDPS')
            if inf is None or not inf.get('Id'): raise ValueError('infDPS/Id ausente')
            if inf.findtext(f'{{{NS}}}tpAmb')!='2': raise ValueError('A DPS deve indicar tpAmb=2 (testes)')
            if root.find('{http://www.w3.org/2000/09/xmldsig#}Signature') is not None: raise ValueError('Envie DPS sem assinatura')
            key,cert,chain=pkcs12.load_key_and_certificates(request.files['cert'].read(1_000_001),request.form['password'].encode())
            if not key or not cert: raise ValueError('Certificado inválido')
            certpem=cert.public_bytes(Encoding.PEM)
            keypem=key.private_bytes(Encoding.PEM,PrivateFormat.PKCS8,NoEncryption())
            signer=XMLSigner(method=methods.enveloped,signature_algorithm='rsa-sha256',digest_algorithm='sha256',c14n_algorithm='http://www.w3.org/TR/2001/REC-xml-c14n-20010315')
            signed=signer.sign(root,key=keypem,cert=certpem,reference_uri='#'+inf.get('Id'),id_attribute='Id')
            payload={'dpsXmlGZipB64':base64.b64encode(gzip.compress(etree.tostring(signed,encoding='UTF-8',xml_declaration=True))).decode()}
            with tempfile.TemporaryDirectory() as tmp:
                cp=Path(tmp)/'cert.pem'; kp=Path(tmp)/'key.pem'
                cp.write_bytes(certpem+b''.join(c.public_bytes(Encoding.PEM) for c in (chain or [])))
                kp.write_bytes(keypem); os.chmod(kp,0o600)
                r=requests.post(BASE+'/nfse',json=payload,cert=(str(cp),str(kp)),timeout=45,allow_redirects=False)
            result=f'HTTP {r.status_code}\n'+r.text[:30000]
        except Exception as e: result='Falha: '+str(e)
    return render_template_string(PAGE,result=result)
app.config['MAX_CONTENT_LENGTH']=4_000_000
if __name__=='__main__': app.run(host='127.0.0.1',port=5050,debug=False)
