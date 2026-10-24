from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from rdflib import Graph,Namespace,RDF,RDFS,OWL,Literal
import conservative_fusion as fusion


def test_fusion_preserves_all_base_triples_classes_and_old_uri():
 n=Namespace('http://example.org/library/');g=Graph()
 for name in ('Student','Teacher','Course'):g.add((n[name],RDF.type,OWL.Class))
 g.add((n.takes,RDF.type,OWL.ObjectProperty));g.add((n.takes,RDFS.domain,n.Student));g.add((n.takes,RDFS.range,n.Course));g.add((n.Student,RDFS.label,Literal('学生',lang='zh')))
 base={'classes':[{'id':x} for x in ('Student','Teacher','Course')],'object_properties':[{'id':'takes','domain':'Student','range':'Course'}]}
 donor={'object_properties':[{'id':'takes','domain':'Teacher','range':'Course'},{'id':'takes','domain':'Student','range':'Teacher'},{'id':'knows','domain':'Student','range':'Ghost'}]}
 out,details=fusion.combine(g,base,donor)
 assert set(g)<=set(out)
 assert set(g.subjects(RDF.type,OWL.Class))==set(out.subjects(RDF.type,OWL.Class))
 assert (n.takes,RDFS.domain,n.Student) in out
 assert (n['object.Teacher.takes'],RDFS.domain,n.Teacher) in out
 assert len(details['accepted'])==1
 assert len(details['rejected'])==2
