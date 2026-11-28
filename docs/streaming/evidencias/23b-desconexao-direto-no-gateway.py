import httpx,os,time,json
P='http://provider-fake:8090'; G='http://gateway:4000'
httpx.post(P+'/admin/reset')
body={'model':'reply-suggestion','stream':True,'stream_options':{'include_usage':True},'messages':[{'role':'user','content':'TASK: suggest\nMeu pedido #481516 não chegou e já passou do prazo, urgente'}]}
n=0; t0=time.perf_counter()
with httpx.stream('POST',G+'/v1/chat/completions',json=body,headers={'Authorization':'Bearer '+os.environ['HELPDESK_GATEWAY_KEY']},timeout=60) as r:
    for l in r.iter_lines():
        if l.startswith('data: {'): n+=1
        if n>=20: break
closed=time.perf_counter()-t0
print('cliente fechou a conexão com o gateway aos', round(closed,2),'s, depois de',n,'chunks')
out=[]
for w in (1,3,6,16):
    time.sleep(max(0,w-(time.perf_counter()-t0-closed)))
    c=httpx.get(P+'/admin/calls').json()
    out.append({'s_apos_fechar':w,'chamadas':[{k:x[k] for k in ('model','stream','status','output_tokens','duration_ms')} for x in c]})
    print(w, out[-1]['chamadas'])
json.dump({'descricao':'cliente fecha a conexão DIRETO com o gateway depois de 20 chunks (sem app nem borda)','fechou_aos_s':round(closed,3),'snapshots':out},open('/w/docs/streaming/evidencias/23b-desconexao-direto-no-gateway.json','w'),ensure_ascii=False,indent=1)
httpx.post(P+'/admin/reset')
