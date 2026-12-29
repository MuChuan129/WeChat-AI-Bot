"""Optimized for the installed 0.6B CustomVoice configuration and batch size one."""
import functools,torch
from qwen_tts.core.models.modeling_qwen3_tts import Qwen3TTSTalkerOutputWithPast as Output

def draw(logits):
    scores=logits[:, -1, :].to(copy=True,dtype=torch.float32)/0.9
    cutoff=torch.topk(scores,50)[0][...,-1,None]
    scores=scores.masked_fill(scores<cutoff,-float('inf'))
    return torch.multinomial(torch.nn.functional.softmax(scores,dim=-1),1)
def run(net,x):
    past=None
    seq=[]
    for i in range(15):
        y=net(inputs_embeds=x if not i else None,input_ids=seq[-1] if i else None,
              generation_steps=i,use_cache=True,past_key_values=past,output_hidden_states=False)
        past=y.past_key_values
        seq.append(draw(y.logits))
    return torch.cat(seq,dim=1)
class FixedKV:
    def __init__(self,model,n):
        self.n=n
        cfg=model.config
        self.kv=torch.zeros((len(model.layers),2,1,cfg.num_key_value_heads,n,cfg.head_dim),device='cuda')
    def fill(self,cache):
        for block,src in zip(self.kv,cache.layers):
            l=src.keys.shape[-2]
            block[0,:,:,:l].copy_(src.keys)
            block[1,:,:,:l].copy_(src.values)
    def update(self,k,v,i,opts):
        a,b=self.kv[i].unbind()
        a.index_copy_(2,opts['cache_position'],k)
        b.index_copy_(2,opts['cache_position'],v)
        return a,b
def setup(model):
    talk=model.model.talker
    table=talk.get_text_embeddings()
    # The 1.16 GiB text table is used only at prompt time.
    table.cpu()
    lookup=table.forward
    table.forward=lambda ids:lookup(ids.cpu()).to(ids.device)
    torch.cuda.empty_cache()
    dec=model.model.speech_tokenizer
    dec.model.decoder.to(device='cuda',dtype=torch.float32)
    dec.device=torch.device('cuda')
    return talk

def block(net,cache,x,pos,indices):
    positions=pos.view(1,1,1).expand(3,1,1)
    rotary=net.rotary_emb(x,positions)
    mask=(indices<=pos).view(1,1,1,-1)
    for layer in net.layers:
        x=layer(x,attention_mask=mask,position_ids=positions[0],past_key_values=cache,
                use_cache=True,cache_position=pos,position_embeddings=rotary)[0]
    return net.norm(x)
# Keep the indices and fixed buffers alive for the entire lifetime of all graphs.
# The mask must never refer to memory freed after capture.
class Segment(FixedKV):
    def __init__(self,shared,n):
        self.n=n
        self.kv=shared.kv[:,:,:,:,:n]
        self.indices=torch.arange(n,device='cuda')
def one(t,cache,token,last,pad,pos):
    emb=t.get_input_embeddings()(token)
    others=run(t.code_predictor,torch.cat((last,emb),dim=1))
    codes=torch.cat((token,others),dim=-1)
    parts=[emb]+[layer(others[:,i:i+1]) for i,layer in enumerate(t.code_predictor.get_input_embeddings())]
    x=torch.cat(parts,dim=1).sum(dim=1,keepdim=True)+pad
    h=block(t.model,cache,x,pos,cache.indices)
    return t.codec_head(h),h,codes

@torch.inference_mode()
def enable(model):
    t=setup(model)
    old=t.forward
    token=torch.zeros((1,1),device='cuda',dtype=torch.long)
    last=torch.zeros((1,1,1024),device='cuda')
    pad=torch.zeros_like(last)
    pos=torch.zeros(1,device='cuda',dtype=torch.long)
    # All requests run serially. Each prompt overwrites its prefix.
    shared=FixedKV(t.model,1280)
    graphs=[]
    s=torch.cuda.Stream()
    s.wait_stream(torch.cuda.current_stream())
    for n in (320,768,1280):
        seg=Segment(shared,n)
        args=(t,seg,token,last,pad,pos)
        with torch.cuda.stream(s):
            for _ in range(2):one(*args)
        torch.cuda.current_stream().wait_stream(s)
        graph=torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph,stream=s):
            result=one(*args)
        graphs.append((seg,graph,result))
    @functools.wraps(old)
    def fast(**kw):
        prompt=kw.get('inputs_embeds')
        if prompt is not None and prompt.shape[1]>1:
            if prompt.shape[0]!=1 or not kw['subtalker_dosample'] or kw['subtalker_top_k']!=50 or kw['subtalker_top_p']!=1 or kw['subtalker_temperature']!=.9:
                raise ValueError("Unsupported Qwen TTS sampling options")
            out=old(**kw)
            shared.fill(out.past_key_values)
            return out
        num=kw['generation_step']
        trail=kw['trailing_text_hidden']
        pad.copy_(trail[:,num:num+1] if num<trail.shape[1] else kw['tts_pad_embed'])
        token.copy_(kw['input_ids'])
        last.copy_(kw['past_hidden'])
        pos.copy_(kw['cache_position'])
        length=kw['attention_mask'].shape[1]
        for seg,graph,result in graphs:
            if length<=seg.n:break
        else:raise ValueError("超出缓存长度")
        graph.replay()
        logits,h,codes=(v.clone() for v in result)
        return Output(logits=logits,past_key_values=kw['past_key_values'],hidden_states=((h,),codes),
                      past_hidden=h,generation_step=num+1,trailing_text_hidden=trail,tts_pad_embed=kw['tts_pad_embed'])
    t.forward=fast
