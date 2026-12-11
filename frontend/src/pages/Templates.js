import React, { useState, useEffect, useCallback } from 'react';
import toast from 'react-hot-toast';
import { useAuth } from '../contexts/AuthContext';
import LoadingSpinner from '../components/LoadingSpinner';
import { templatesService, categoriesService } from '../services/api';
import {
  PlusIcon,
  MagnifyingGlassIcon,
  DocumentDuplicateIcon,
  PencilIcon,
  TrashIcon
} from '@heroicons/react/24/outline';

const emptyForm = {
  name: '',
  description: '',
  category_id: '',
  fields: [],
  is_active: true
};

const emptyField = { name: '', type: 'text', required: false, options: '' };

const errorMessage = (error, fallback) => {
  const detail = error?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
};

function Templates() {
  const { isAdmin } = useAuth();
  const [templates, setTemplates] = useState([]);
  const [categories, setCategories] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [searchTerm, setSearchTerm] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('');
  const [showModal, setShowModal] = useState(false);
  const [editingTemplate, setEditingTemplate] = useState(null);
  const [formData, setFormData] = useState(emptyForm);

  const loadTemplates = useCallback(async () => {
    try {
      const params = {};
      if (searchTerm) params.search = searchTerm;
      if (selectedCategory) params.category_id = selectedCategory;
      const response = await templatesService.getTemplates(params);
      setTemplates(response.data);
    } catch (error) {
      toast.error(errorMessage(error, 'Erro ao carregar templates'));
    } finally {
      setLoading(false);
    }
  }, [searchTerm, selectedCategory]);

  useEffect(() => {
    const timer = setTimeout(loadTemplates, 300);
    return () => clearTimeout(timer);
  }, [loadTemplates]);

  useEffect(() => {
    categoriesService.getCategories({ is_active: 'true', limit: 100 })
      .then((r) => setCategories(r.data))
      .catch(() => setCategories([]));
  }, []);

  const closeModal = () => {
    setShowModal(false);
    setEditingTemplate(null);
    setFormData(emptyForm);
  };

  const handleEdit = (template) => {
    setEditingTemplate(template);
    setFormData({
      name: template.name,
      description: template.description || '',
      category_id: template.category_id ? String(template.category_id) : '',
      fields: (template.fields || []).map((f) => ({ ...f, options: (f.options || []).join(', ') })),
      is_active: template.is_active
    });
    setShowModal(true);
  };

  const updateField = (index, patch) => {
    setFormData((prev) => ({
      ...prev,
      fields: prev.fields.map((f, i) => (i === index ? { ...f, ...patch } : f))
    }));
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    const payload = {
      name: formData.name,
      description: formData.description || null,
      category_id: formData.category_id ? Number(formData.category_id) : null,
      is_active: formData.is_active,
      fields: formData.fields.map((f) => ({
        name: f.name,
        type: f.type,
        required: f.required,
        options: f.type === 'select'
          ? f.options.split(',').map((o) => o.trim()).filter(Boolean)
          : []
      }))
    };

    setSaving(true);
    try {
      if (editingTemplate) {
        await templatesService.updateTemplate(editingTemplate.id, payload);
        toast.success('Template atualizado');
      } else {
        await templatesService.createTemplate(payload);
        toast.success('Template criado');
      }
      closeModal();
      loadTemplates();
    } catch (error) {
      toast.error(errorMessage(error, 'Erro ao salvar template'));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (template) => {
    if (!window.confirm(`Excluir definitivamente o template "${template.name}"?`)) return;
    try {
      await templatesService.deleteTemplate(template.id);
      toast.success('Template excluído');
      loadTemplates();
    } catch (error) {
      toast.error(errorMessage(error, 'Erro ao excluir template'));
    }
  };

  if (loading) {
    return <LoadingSpinner />;
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Templates de Tickets</h1>
          <p className="text-gray-600">
            Formulários pré-definidos para a abertura rápida de tickets
          </p>
        </div>
        {isAdmin && (
          <button
            onClick={() => setShowModal(true)}
            className="inline-flex items-center px-4 py-2 bg-blue-600 text-white border border-transparent rounded-md shadow-sm text-sm font-medium hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500"
          >
            <PlusIcon className="h-4 w-4 mr-2" />
            Novo Template
          </button>
        )}
      </div>

      <div className="bg-white p-6 rounded-lg shadow-sm">
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="md:col-span-2">
            <div className="relative">
              <MagnifyingGlassIcon className="absolute left-3 top-3 h-4 w-4 text-gray-400" />
              <input
                type="text"
                placeholder="Buscar templates..."
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                className="pl-10 w-full px-3 py-2 bg-white border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>
          </div>
          <select
            value={selectedCategory}
            onChange={(e) => setSelectedCategory(e.target.value)}
            className="w-full px-3 py-2 bg-white border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
          >
            <option value="">Todas as categorias</option>
            {categories.map((category) => (
              <option key={category.id} value={category.id}>{category.name}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="space-y-4">
        {templates.map((template) => (
          <div
            key={template.id}
            className="bg-white border border-gray-200 rounded-lg p-6 shadow-sm hover:shadow-md transition-shadow"
          >
            <div className="flex items-start justify-between">
              <div className="flex-1">
                <div className="flex items-center space-x-3 mb-2">
                  <DocumentDuplicateIcon className="h-5 w-5 text-blue-500" />
                  <h3 className="text-lg font-medium text-gray-900">{template.name}</h3>
                  <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${
                    template.is_active ? 'text-green-600 bg-green-100' : 'text-red-600 bg-red-100'
                  }`}>
                    {template.is_active ? 'Ativo' : 'Inativo'}
                  </span>
                </div>
                {template.description && (
                  <p className="text-sm text-gray-600 mb-3">{template.description}</p>
                )}
                <div className="flex items-center space-x-4 text-xs text-gray-500">
                  <span>Categoria: {template.category?.name || '—'}</span>
                  <span>Campos: {template.fields.length}</span>
                </div>
              </div>

              {isAdmin && (
                <div className="flex space-x-2 ml-4">
                  <button
                    onClick={() => handleEdit(template)}
                    className="p-1 text-gray-400 hover:text-gray-600"
                    title="Editar"
                  >
                    <PencilIcon className="h-4 w-4" />
                  </button>
                  <button
                    onClick={() => handleDelete(template)}
                    className="p-1 text-red-500 hover:text-red-700"
                    title="Excluir"
                  >
                    <TrashIcon className="h-4 w-4" />
                  </button>
                </div>
              )}
            </div>
          </div>
        ))}
      </div>

      {templates.length === 0 && (
        <div className="text-center py-12 bg-white rounded-lg">
          <DocumentDuplicateIcon className="mx-auto h-12 w-12 text-gray-400" />
          <h3 className="mt-2 text-sm font-medium text-gray-900">Nenhum template encontrado</h3>
          <p className="mt-1 text-sm text-gray-500">
            {searchTerm ? 'Tente buscar com outros termos.' : isAdmin ? 'Comece criando um novo template.' : 'Nenhum template disponível.'}
          </p>
        </div>
      )}

      {showModal && (
        <div className="fixed inset-0 bg-gray-600 bg-opacity-50 overflow-y-auto h-full w-full z-50">
          <div className="relative top-10 mx-auto p-5 border w-11/12 md:w-2/3 lg:w-1/2 shadow-lg rounded-md bg-white max-h-screen overflow-y-auto">
            <h3 className="text-lg font-medium text-gray-900 mb-4">
              {editingTemplate ? 'Editar Template' : 'Novo Template'}
            </h3>

            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label className="block text-sm font-medium text-gray-700 mb-2">Nome do Template</label>
                <input
                  type="text"
                  required
                  value={formData.name}
                  onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                  className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>

              <div>
                <label className="block text-sm font-medium text-gray-700 mb-2">Descrição</label>
                <textarea
                  value={formData.description}
                  onChange={(e) => setFormData({ ...formData, description: e.target.value })}
                  rows={3}
                  className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>

              <div>
                <label className="block text-sm font-medium text-gray-700 mb-2">Categoria</label>
                <select
                  value={formData.category_id}
                  onChange={(e) => setFormData({ ...formData, category_id: e.target.value })}
                  className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">Sem categoria</option>
                  {categories.map((category) => (
                    <option key={category.id} value={category.id}>{category.name}</option>
                  ))}
                </select>
              </div>

              <div className="border border-gray-200 rounded-md p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <label className="block text-sm font-medium text-gray-700">Campos do formulário</label>
                  <button
                    type="button"
                    onClick={() => setFormData({ ...formData, fields: [...formData.fields, { ...emptyField }] })}
                    className="text-sm text-blue-600 hover:text-blue-800"
                  >
                    + Adicionar campo
                  </button>
                </div>

                {formData.fields.length === 0 && (
                  <p className="text-sm text-gray-500">Nenhum campo. O ticket usará apenas título e descrição.</p>
                )}

                {formData.fields.map((field, index) => (
                  <div key={index} className="grid grid-cols-12 gap-2 items-start">
                    <input
                      type="text"
                      required
                      placeholder="Nome do campo"
                      value={field.name}
                      onChange={(e) => updateField(index, { name: e.target.value })}
                      className="col-span-4 px-2 py-1 border border-gray-300 rounded-md text-sm"
                    />
                    <select
                      value={field.type}
                      onChange={(e) => updateField(index, { type: e.target.value })}
                      className="col-span-3 px-2 py-1 border border-gray-300 rounded-md text-sm"
                    >
                      <option value="text">Texto</option>
                      <option value="textarea">Texto longo</option>
                      <option value="select">Lista</option>
                    </select>
                    <label className="col-span-2 flex items-center text-xs text-gray-700">
                      <input
                        type="checkbox"
                        checked={field.required}
                        onChange={(e) => updateField(index, { required: e.target.checked })}
                        className="mr-1"
                      />
                      Obrigatório
                    </label>
                    <button
                      type="button"
                      onClick={() => setFormData({ ...formData, fields: formData.fields.filter((_, i) => i !== index) })}
                      className="col-span-1 text-red-500 hover:text-red-700"
                      title="Remover campo"
                    >
                      <TrashIcon className="h-4 w-4" />
                    </button>
                    {field.type === 'select' && (
                      <input
                        type="text"
                        required
                        placeholder="Opções separadas por vírgula (ex.: Baixa, Média, Alta)"
                        value={field.options}
                        onChange={(e) => updateField(index, { options: e.target.value })}
                        className="col-span-12 px-2 py-1 border border-gray-300 rounded-md text-sm"
                      />
                    )}
                  </div>
                ))}
              </div>

              <div className="flex items-center">
                <input
                  type="checkbox"
                  id="is_active"
                  checked={formData.is_active}
                  onChange={(e) => setFormData({ ...formData, is_active: e.target.checked })}
                  className="h-4 w-4 text-blue-600 focus:ring-blue-500 border-gray-300 rounded"
                />
                <label htmlFor="is_active" className="ml-2 text-sm text-gray-700">Template ativo</label>
              </div>

              <div className="flex justify-end space-x-3 pt-4">
                <button
                  type="button"
                  onClick={closeModal}
                  className="px-4 py-2 bg-gray-300 text-gray-700 rounded-md hover:bg-gray-400"
                >
                  Cancelar
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="px-4 py-2 bg-blue-600 text-white rounded-md hover:bg-blue-700 disabled:opacity-50"
                >
                  {saving ? 'Salvando...' : editingTemplate ? 'Atualizar' : 'Criar'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

export default Templates;
