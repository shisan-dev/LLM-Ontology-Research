import os
import csv
from rdflib import Graph, Namespace, RDF, RDFS, OWL, Literal, URIRef, XSD

models = ['GPT4', 'GPT3.5', 'Gemini']
ontology_folder = "../Ontology/"
concept_relations_folder = "Concepts_relations"

# Define namespaces
DLPROV = Namespace("https://w3id.org/dlprov#")
PROV = Namespace("http://www.w3.org/ns/prov#")

def _parse_bilingual(items_str):
    """Parse bilingual entries of the form 'en:zh' or legacy plain 'en'.

    Returns list of (en_id, zh_label) tuples.
    """
    result = []
    if not items_str:
        return result
    for item in items_str.split(','):
        item = item.strip()
        if not item:
            continue
        parts = item.split(':', 1)
        en_part = parts[0].strip()
        zh_part = parts[1].strip() if len(parts) > 1 else en_part
        if en_part:
            result.append((en_part, zh_part))
    return result


# Function to load concept relations from concept_relations.txt
def load_concept_relations(file_path):
    concepts = []
    relationships = []
    data_properties = []
    inverse_properties = []

    with open(file_path, 'r') as file:
        lines = file.readlines()

        current_section = None
        current_raw = ""
        for line in lines:
            line = line.strip()
            if line.startswith('Concepts:'):
                if current_section and current_raw:
                    # Write accumulated mixed bilingual items
                    if current_section == 'Concepts':
                        concepts.extend(_parse_bilingual(current_raw))
                    elif current_section == 'Relationships':
                        relationships.extend(_parse_bilingual(current_raw))
                    elif current_section == 'DataProperties':
                        data_properties.extend(_parse_bilingual(current_raw))
                    elif current_section == 'InverseProperties':
                        inverse_properties.extend(_parse_bilingual(current_raw))
                current_section = 'Concepts'
                current_raw = line.split(':', 1)[1].strip()
            elif line.startswith('Relationships:'):
                if current_section and current_raw:
                    if current_section == 'Concepts':
                        concepts.extend(_parse_bilingual(current_raw))
                    elif current_section == 'Relationships':
                        relationships.extend(_parse_bilingual(current_raw))
                    elif current_section == 'DataProperties':
                        data_properties.extend(_parse_bilingual(current_raw))
                    elif current_section == 'InverseProperties':
                        inverse_properties.extend(_parse_bilingual(current_raw))
                current_section = 'Relationships'
                current_raw = line.split(':', 1)[1].strip()
            elif line.startswith('DataProperties:'):
                if current_section and current_raw:
                    if current_section == 'Concepts':
                        concepts.extend(_parse_bilingual(current_raw))
                    elif current_section == 'Relationships':
                        relationships.extend(_parse_bilingual(current_raw))
                    elif current_section == 'DataProperties':
                        data_properties.extend(_parse_bilingual(current_raw))
                    elif current_section == 'InverseProperties':
                        inverse_properties.extend(_parse_bilingual(current_raw))
                current_section = 'DataProperties'
                current_raw = line.split(':', 1)[1].strip()
            elif line.startswith('InverseProperties:'):
                if current_section and current_raw:
                    if current_section == 'Concepts':
                        concepts.extend(_parse_bilingual(current_raw))
                    elif current_section == 'Relationships':
                        relationships.extend(_parse_bilingual(current_raw))
                    elif current_section == 'DataProperties':
                        data_properties.extend(_parse_bilingual(current_raw))
                    elif current_section == 'InverseProperties':
                        inverse_properties.extend(_parse_bilingual(current_raw))
                current_section = 'InverseProperties'
                current_raw = line.split(':', 1)[1].strip()
            elif current_section and line:
                current_raw += ', ' + line

        # Flush last section
        if current_section and current_raw:
            if current_section == 'Concepts':
                concepts.extend(_parse_bilingual(current_raw))
            elif current_section == 'Relationships':
                relationships.extend(_parse_bilingual(current_raw))
            elif current_section == 'DataProperties':
                data_properties.extend(_parse_bilingual(current_raw))
            elif current_section == 'InverseProperties':
                inverse_properties.extend(_parse_bilingual(current_raw))

    return concepts, relationships, data_properties, inverse_properties


# Function to create RDF triples for concepts, relationships, properties
def create_ontology(model_name, concepts, relationships, data_properties, inverse_properties):
    g = Graph()
    g.bind("dlprov", DLPROV)
    print(f'model_name:{model_name}')
    print(f'concepts:{concepts}')
    print(f'relationships:{relationships}')

    # Each element is now a (en_id, zh_label) tuple from _parse_bilingual
    # Define classes (concepts) as subclasses of DLPROV:Entity
    for item in concepts:
        en_id, zh_label = item if isinstance(item, tuple) else (item, item)
        concept_uri = DLPROV[en_id]
        print(f'concept_uri:{concept_uri}')
        g.add((concept_uri, RDF.type, OWL.Class))
        g.add((concept_uri, RDFS.subClassOf, PROV.Entity))
        g.add((concept_uri, RDFS.label, Literal(zh_label, datatype=XSD.string)))
        g.add((concept_uri, RDFS.label, Literal(en_id, lang="en")))
        g.add((concept_uri, RDFS.label, Literal(zh_label, lang="zh")))

    # Define relationships (object properties)
    for item in relationships:
        en_id, zh_label = item if isinstance(item, tuple) else (item, item)
        rel_uri = DLPROV[en_id]
        print(f'rel_uri:{rel_uri}')
        g.add((rel_uri, RDF.type, OWL.ObjectProperty))
        g.add((rel_uri, RDFS.label, Literal(zh_label, datatype=XSD.string)))
        g.add((rel_uri, RDFS.label, Literal(en_id, lang="en")))
        g.add((rel_uri, RDFS.label, Literal(zh_label, lang="zh")))

    # Define data properties
    for item in data_properties:
        en_id, zh_label = item if isinstance(item, tuple) else (item, item)
        prop_uri = DLPROV[en_id]
        print(f'prop_uri:{prop_uri}')
        g.add((prop_uri, RDF.type, OWL.DatatypeProperty))
        g.add((prop_uri, RDFS.label, Literal(zh_label, datatype=XSD.string)))
        g.add((prop_uri, RDFS.label, Literal(en_id, lang="en")))
        g.add((prop_uri, RDFS.label, Literal(zh_label, lang="zh")))

    # Define inverse properties
    for item in inverse_properties:
        en_id, zh_label = item if isinstance(item, tuple) else (item, item)
        inv_prop_uri = DLPROV[en_id]
        print(f'inv_prop_uri:{inv_prop_uri}')
        g.add((inv_prop_uri, RDF.type, OWL.ObjectProperty))
        g.add((inv_prop_uri, OWL.inverseOf, inv_prop_uri))
        g.add((inv_prop_uri, RDFS.label, Literal(zh_label, datatype=XSD.string)))
        g.add((inv_prop_uri, RDFS.label, Literal(en_id, lang="en")))
        g.add((inv_prop_uri, RDFS.label, Literal(zh_label, lang="zh")))

    # # Define relationships between concepts and properties (for demonstration)
    # # These should be replaced with actual relationships from your data
    # for concept in concepts:
    #     for rel in relationships:
    #         g.add((DLPROV[concept], DLPROV[rel], DLPROV[concept + '_' + rel]))

    # Save the ontology to a Turtle file
    ontology_folder_path = os.path.join(ontology_folder, model_name, 'Ontology')
    os.makedirs(ontology_folder_path, exist_ok=True)
    ontology_file = os.path.join(ontology_folder_path, f'dlprov.ttl')
    print(ontology_file)
    g.serialize(destination=ontology_file, format='turtle')
    print(g.serialize(format='turtle'))

    print(f'Ontology for {model_name} created and saved at {ontology_file}')

# Main script
if __name__ == "__main__":
    # List of models with their concept_relations.txt paths
    for model in models:
        model_folder = os.path.join(ontology_folder, model, concept_relations_folder)
        if not os.path.isdir(model_folder):
            print(f"Warning: {concept_relations_folder} folder not found for {model}. Skipping.")
            continue     
    
    
        concept_relations_file = os.path.join(model_folder, 'concept_relation_data_inverse.txt')
        
        concepts, relationships, data_properties, inverse_properties = load_concept_relations(concept_relations_file)
        create_ontology(model, concepts, relationships, data_properties, inverse_properties)
