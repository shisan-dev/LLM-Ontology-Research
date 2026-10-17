import os
import re
import torch

# ------------------------------------------------------------------
# Ascend NPU adaptation (SCOW AI platform, npu-queue = Ascend 910B).
# The author's original code used bitsandbytes 4-bit NF4 quantization,
# which is NVIDIA-CUDA-only and does not exist on Ascend NPUs.
# Here we auto-detect the device and load the model in bf16 instead,
# letting accelerate's device_map='auto' shard it across all cards
# visible to the container (e.g. 2 x 910B 64GB for a 32B model).
# ------------------------------------------------------------------
try:
    import torch_npu  # noqa: F401  -- registers the 'npu' device with torch
    _NPU_AVAILABLE = torch.npu.is_available()
except ImportError:
    _NPU_AVAILABLE = False

CUDA_AVAILABLE = torch.cuda.is_available()
DEVICE = 'npu' if _NPU_AVAILABLE else ('cuda' if CUDA_AVAILABLE else 'cpu')

import transformers
from langchain.embeddings import HuggingFaceEmbeddings
from transformers import AutoTokenizer, AutoModelForCausalLM, pipeline
from langchain import HuggingFacePipeline
from huggingface_hub import login
from dotenv import load_dotenv
from rdflib import Graph, Namespace

access_token_read = ""
# Only call login when a token is actually set (login("") raises in recent hub versions)
if access_token_read:
    login(token=access_token_read)


def load_llm(model_id, embedding_model_id):
    # NOTE: no BitsAndBytesConfig here -- NF4 4-bit quantization is
    # CUDA-only. On Ascend we load bf16 weights across multiple cards.
    embeddings = HuggingFaceEmbeddings(model_name=embedding_model_id, model_kwargs={'device': DEVICE})
    model_config = transformers.AutoConfig.from_pretrained(model_id)
    tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(model_id,
        trust_remote_code=True,
        config=model_config,
        torch_dtype=torch.bfloat16,   # replaces the removed 4-bit quantization_config
        device_map='auto')
    model.eval()
    pipe = pipeline(model=model, tokenizer=tokenizer,
        #return_full_text=True,  # langchain expects the full text
        task='text-generation',
        temperature=0.00001,
        max_new_tokens=25000,  # max number of tokens to generate in the output
        #repetition_penalty=1.1,  # without this output begins repeating
        device_map = "auto"
    )
    llm = HuggingFacePipeline(pipeline=pipe, model_kwargs={'temperature':0.00001})
    return llm


def load_cqs(CQs_path):
    with open(CQs_path) as f:
        lines = f.readlines()
    CQs = [l[:-1] for l in lines]
    return CQs


def read_txt(txt_path):
    with open(txt_path,'r') as f:
        content = f.read()
    return content


def get_embeddings(embedding_model_id):
    return HuggingFaceEmbeddings(model_name=embedding_model_id, model_kwargs={'device': DEVICE})


def get_base_onto_class(owl_file):
    g = Graph()
    g.parse(owl_file)

    # Define commonly used namespaces
    RDF = Namespace("http://www.w3.org/1999/02/22-rdf-syntax-ns#")
    OWL = Namespace("http://www.w3.org/2002/07/owl#")

    classes = []
    relations = []
    # Find classes
    for class_uri in g.subjects(RDF.type, OWL.Class):
        class_label = class_uri.split('#')[-1]
        classes.append(class_label)

    # Find properties
    for prop_uri in g.subjects(RDF.type, OWL.ObjectProperty):
        prop_label = prop_uri.split('#')[-1]
        relations.append(prop_label)
    return classes, relations


def remove_question_and_query(text):
    if "Question:" in text:
        return text[:text.index("Question:")]
    elif "Query:" in text:
        return text[:text.index("Query:")]
    elif "References" in text:
        return text[:text.index("References")]
    elif "Reference(s):" in text:
        return text[:text.index("Reference(s):")]
    elif "Answer:" in text:
        return text[:text.index("Answer:")]
    elif "%Query Query:" in text:
        return text[:text.index("%Query Query:")]
    elif "%Explanation Explanation:" in text:
        return text[:text.index("%Explanation Explanation:")]
    elif "%Context Context:" in text:
        return text[:text.index("%Context Context:")]
    elif "%Context" in text:
        return text[:text.index("%Context")]
    elif "%Explanation" in text:
        return text[:text.index("%Explanation")]
    else:
        return text


def remove_repeated_sentences(text):
    sentences = text.split('.')
    seen = set()
    result = []
    for sentence in sentences:
        sentence = sentence.strip().replace('\n', ' ')
        sentence = re.sub(r'\s+', ' ', sentence)
        if sentence.strip() not in seen:
            seen.add(sentence.strip())
            result.append(sentence.strip())
    return '. '.join(result)


def extract_and_save_concepts(result, output_file_path):
    with open(output_file_path, 'w') as f:
        result = result.replace('Knowledge Graph:', '')
        f.write(result)
    print(f"Result: {result}")
    print("\n")
